#!/data/data/com.termux/files/usr/bin/bash
# ~/worker.sh - run the moto's jobs only while nobody is using the phone.
#
# The moto is the owner's spare phone (decision 2026-12-19): no night window,
# work whenever it is idle. Every TICK seconds:
#   screen on (phone in use)          -> freeze VAHAN at once (SIGSTOP: no CPU, no data)
#   screen off for SETTLE s, on Wi-Fi,
#     battery ok (charging or >= MIN_BATT%) -> resume / start VAHAN, run the weekly
#                                              station scrape when it is due
#   no Wi-Fi / low battery            -> freeze the same way
#   frozen for MAX_FREEZE s           -> stop VAHAN cleanly (~/.vahan-stop) and wait
#                                        RETRY_AFTER_USE (1 h) before trying again; it
#                                        restarts from its journal, so no finished read
#                                        is lost or repeated
# Owner override from the laptop or the Pixel (over Tailscale):
#   ssh moto worker-ctl status | resume | pause <hours>
#
# Console: every state change (paused / resumed / waiting, with the reason and
# the battery) is sent to the VAHAN panel via scripts.vahan_phone_report, in the
# background, so a slow network never holds up this loop.
#
# Screen state: Termux was granted android.permission.DUMP over adb, so
# /system/bin/dumpsys power shows mWakefulness=Awake|Dozing|Asleep.
# Started (and restarted if it died) by ~/vahan-keepalive.sh.
# Log: /sdcard/Download/worker/worker.log
export PREFIX=/data/data/com.termux/files/usr
export PATH="$PREFIX/bin:$PATH"

TICK=30            # seconds between checks
SETTLE=120         # screen must be off this long before work starts/resumes
MAX_FREEZE=600     # frozen longer than this -> clean stop
RETRY_AFTER_USE=3600 # after that stop, wait this long before trying again (owner, 2026-12-19)
MIN_BATT=15        # % needed when not charging (owner's call 2026-12-21; was 40)
VAHAN_BACKOFF=1800 # after the runner exits, wait this long before starting it again
STATIONS_EVERY=$((7 * 24 * 3600))

V=/sdcard/Download/vahan
W=/sdcard/Download/worker
LOG="$W/worker.log"
STATE="$W/state.txt"
PIDFILE="$HOME/.worker.pid"
STOPFILE="$HOME/.vahan-stop"
CMDFILE="$HOME/.worker-cmd"   # written by worker-ctl: "resume" | "pause <hours>"
STATIONS_MARK="$HOME/.stations-last"
mkdir -p "$W"

# --- single instance -------------------------------------------------------
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  exit 0
fi
echo $$ > "$PIDFILE"
trap 'rm -f "$PIDFILE"' EXIT

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
now() { date +%s; }

# --- probes ------------------------------------------------------------------
WARNED_SCREEN=""
screen_on() {
  local w
  w=$(/system/bin/dumpsys power 2>/dev/null | grep -m1 -oE 'mWakefulness=[A-Za-z]+')
  if [ -z "$w" ] && [ -z "$WARNED_SCREEN" ]; then
    # DUMP grant lost (e.g. Termux reinstalled): re-run from the laptop
    #   adb shell pm grant com.termux android.permission.DUMP
    log "WARNING: cannot read screen state - treating the phone as idle"
    WARNED_SCREEN=1
  fi
  [ "$w" = "mWakefulness=Awake" ]
}
on_wifi() {
  timeout 20 termux-wifi-connectioninfo 2>/dev/null | grep -q '"supplicant_state": "COMPLETED"'
}
battery_ok() {
  local j p
  j=$(timeout 20 termux-battery-status 2>/dev/null) || return 0   # unknown -> allow
  echo "$j" | grep -q '"plugged": "UNPLUGGED"' || return 0          # charging -> ok
  p=$(echo "$j" | grep -oE '"percentage": [0-9]+' | grep -oE '[0-9]+$')
  [ "${p:-100}" -ge "$MIN_BATT" ]
}
battery_pct() {   # prints the percentage, or nothing if unreadable
  timeout 20 termux-battery-status 2>/dev/null | grep -oE '"percentage": [0-9]+' | grep -oE '[0-9]+$'
}

# --- console reports -----------------------------------------------------------
# Never "python -m scripts.vahan_phone_runner ...": vahan_pids() matches that
# name, so a reporter would be frozen, killed or adopted as if it were the run.
report() {   # report <paused|resumed|waiting> [reason]
  local ev=$1 why=${2:-}
  (
    b=$(battery_pct)
    cd "$HOME/vahan" && timeout 90 python -m scripts.vahan_phone_report "$ev" \
      ${why:+--reason "$why"} ${b:+--battery "$b"} >/dev/null 2>&1 \
      || echo "$(date '+%F %T') console report '$ev' not delivered" >> "$LOG"
  ) &
}

# --- VAHAN control -----------------------------------------------------------
VPID=""          # the runner we started
FROZEN_AT=""     # epoch when frozen, empty when running/stopped
NEXT_VAHAN_AT=0  # backoff after an exit
WORK_CHECKED_AT=0
WORK_LEFT=1

vahan_running() { [ -n "$VPID" ] && kill -0 "$VPID" 2>/dev/null; }
# Everything the VAHAN run consists of: runner, scraper, browser.
vahan_pids() {
  pgrep -f 'scripts\.vahan_phone_runner|scripts\.scrape_vahan|chromedriver|chromium|chrome_crashpad'
}
freeze() {
  local p
  for p in $(vahan_pids); do kill -STOP "$p" 2>/dev/null; done
  FROZEN_AT=$(now)
  log "froze VAHAN ($1)"
  report paused "$1"
}
thaw() {
  local p
  for p in $(vahan_pids); do kill -CONT "$p" 2>/dev/null; done
  FROZEN_AT=""
  log "resumed VAHAN${1:+ ($1)}"
}
stop_vahan() {
  local i
  touch "$STOPFILE"
  thaw "to stop it"
  for i in $(seq 1 30); do vahan_running || break; sleep 5; done   # runner checks every 5 s
  if vahan_running; then
    pkill -TERM -f 'scripts\.vahan_phone_runner|scripts\.scrape_vahan' 2>/dev/null
    sleep 10
  fi
  pkill -f 'chromedriver|chromium|chrome_crashpad' 2>/dev/null
  rm -f "$STOPFILE"
  VPID=""
  FROZEN_AT=""
  log "stopped VAHAN ($1) - resumes from its journal next idle spell"
}
vahan_work_left() {
  # --plan is cheap but not free: re-check at most every 10 minutes.
  if [ $(( $(now) - WORK_CHECKED_AT )) -ge 600 ]; then
    WORK_CHECKED_AT=$(now)
    local plan
    plan=$(cd "$HOME/vahan" && python -m scripts.vahan_phone_runner --plan 2>/dev/null)
    WORK_LEFT=0
    if echo "$plan" | grep -qE '^progress [0-9]+/[0-9]+'; then
      local d t
      d=$(echo "$plan" | grep -oE '^progress [0-9]+' | grep -oE '[0-9]+')
      t=$(echo "$plan" | grep -oE '^progress [0-9]+/[0-9]+' | grep -oE '[0-9]+$')
      [ "$d" != "$t" ] && WORK_LEFT=1
    fi
  fi
  [ "$WORK_LEFT" = 1 ]
}
start_vahan() {
  rm -f "$STOPFILE"
  mkdir -p "$HOME/vahan/scripts"
  cp -f "$V/bundle/scripts/vahan_phone_runner.py" "$V/bundle/scripts/vahan_phone_report.py" \
    "$HOME/vahan/scripts/" 2>/dev/null
  (cd "$HOME/vahan" && exec python -u -m scripts.vahan_phone_runner --until +12h \
     >> "$V/cron.log" 2>&1) &
  VPID=$!
  log "started VAHAN runner (pid $VPID)"
}

# --- weekly stations -----------------------------------------------------------
stations_due() {
  # Paused 2026-12-24: this scrape reads the operators' own app feeds (goec,
  # zeon). Resume with `rm ~/.stations-paused` once they have agreed.
  [ -f "$HOME/.stations-paused" ] && return 1
  local last
  last=$(cat "$STATIONS_MARK" 2>/dev/null || echo 0)
  [ $(( $(now) - last )) -ge "$STATIONS_EVERY" ]
}
run_stations() {
  log "station scrape starting"
  "$HOME/stations-run.sh"
  if [ -d "/sdcard/Download/stations/$(date +%Y%m%d)" ]; then
    now > "$STATIONS_MARK"
    log "station scrape done"
  else
    log "station scrape failed - see /sdcard/Download/stations/run.log; retry in 1 h"
    echo $(( $(now) - STATIONS_EVERY + 3600 )) > "$STATIONS_MARK"
  fi
}

# --- owner commands (worker-ctl, over ssh from the laptop or the Pixel) ---------
handle_cmd() {
  [ -f "$CMDFILE" ] || return 0
  local cmd h
  cmd=$(cat "$CMDFILE")
  rm -f "$CMDFILE"
  case "$cmd" in
    resume)
      NEXT_VAHAN_AT=0
      WORK_CHECKED_AT=0
      idle_since=$(( $(now) - SETTLE ))   # skip the 2-min wait; screen-on still wins
      log "owner: resume - starting as soon as the screen is off and Wi-Fi is up"
      ;;
    pause*)
      h=${cmd#pause}; h=${h// /}; h=${h:-1}
      case "$h" in ''|*[!0-9]*) log "owner: bad pause value '$h' - ignored"; return 0 ;; esac
      vahan_running && stop_vahan "paused by owner"
      NEXT_VAHAN_AT=$(( $(now) + h * 3600 ))
      log "owner: pause ${h} h - no VAHAN before $(date -d @"$NEXT_VAHAN_AT" '+%F %H:%M')"
      report waiting "paused by owner until $(date -d @"$NEXT_VAHAN_AT" '+%d %b %H:%M')"
      ;;
    *) log "owner: unknown command '$cmd' - ignored" ;;
  esac
}

write_state() {
  local vs="stopped"
  if vahan_running; then
    if [ -n "$FROZEN_AT" ]; then vs="frozen since $(date -d @"$FROZEN_AT" '+%H:%M')"; else vs="running"; fi
  fi
  {
    echo "updated  $(date '+%F %T')"
    echo "screen   $1"
    echo "VAHAN    $vs"
    if ! vahan_running && [ "$NEXT_VAHAN_AT" -gt "$(now)" ]; then
      echo "next     not before $(date -d @"$NEXT_VAHAN_AT" '+%F %H:%M')  (worker-ctl resume to start now)"
    fi
    echo "stations last $(date -d @"$(cat "$STATIONS_MARK" 2>/dev/null || echo 0)" '+%F %H:%M')"
  } > "$STATE"
}

# --- main loop -----------------------------------------------------------------
log "worker started (pid $$)"
# A runner left over from an earlier worker (e.g. after a redeploy): adopt it,
# so a running campaign isn't interrupted.
if pgrep -f 'scripts\.vahan_phone_runner' >/dev/null; then
  VPID=$(pgrep -f 'scripts\.vahan_phone_runner' | head -1)
  if ps -o stat= -p "$VPID" | grep -q '^T'; then FROZEN_AT=$(now); fi
  log "adopted running VAHAN runner (pid $VPID${FROZEN_AT:+, frozen})"
fi
# Tell the console where things stand. Android (Motorola SmartBackground) kills
# all of Termux about hourly and the keep-alive brings the worker back; without
# this the panel's last word would be a stale "progress" or "paused" and it
# would raise a false alarm. A running, unfrozen run reports for itself.
if [ -z "$VPID" ]; then
  report waiting "worker restarted - starts when the phone is idle"
elif [ -n "$FROZEN_AT" ]; then
  report paused "worker restarted with the run frozen"
fi

idle_since=""
while true; do
  handle_cmd
  t=$(now)

  # The runner ended by itself (campaign done, deadline, error): back off.
  if [ -n "$VPID" ] && ! vahan_running; then
    log "VAHAN runner exited - next start no sooner than $(date -d @$((t + VAHAN_BACKOFF)) '+%H:%M')"
    VPID=""; FROZEN_AT=""
    NEXT_VAHAN_AT=$((t + VAHAN_BACKOFF))
    WORK_CHECKED_AT=0
  fi

  if screen_on; then
    screen="on (in use)"
    idle_since=""
    if vahan_running && [ -z "$FROZEN_AT" ]; then freeze "phone in use"; fi
  else
    screen="off"
    [ -z "$idle_since" ] && idle_since=$t
    if [ $((t - idle_since)) -ge "$SETTLE" ]; then
      # Record why VAHAN is waiting, once per change, so the history shows
      # Wi-Fi/battery gaps (2026-12-21: an 18 h gap had no logged reason).
      # why = the kind of reason (compared, so a falling battery is not a new
      # event every percent); why_text = what the console shows.
      if ! on_wifi; then why="no Wi-Fi"; why_text=$why
      elif ! battery_ok; then why="battery low"; why_text="battery $(battery_pct)% (needs ${MIN_BATT}%)"
      else why=""; why_text=""; fi
      if [ "$why" != "${LAST_WHY:-}" ]; then
        if [ -n "$why" ]; then log "waiting: $why_text"; else log "conditions ok (Wi-Fi + battery)"; fi
        # A running VAHAN gets frozen just below, which reports "paused" itself.
        if [ -n "$why" ] && ! vahan_running && vahan_work_left; then report waiting "$why_text"; fi
        LAST_WHY=$why
      fi
      if [ -z "$why" ]; then
        if [ -n "$FROZEN_AT" ] && vahan_running; then
          thaw "phone idle"
          report resumed "phone idle"
        elif ! vahan_running && [ "$t" -ge "$NEXT_VAHAN_AT" ] && vahan_work_left; then
          start_vahan
        fi
        if stations_due; then run_stations; fi
      elif vahan_running && [ -z "$FROZEN_AT" ]; then
        freeze "$why_text"
      fi
    fi
  fi

  if [ -n "$FROZEN_AT" ] && [ $(( $(now) - FROZEN_AT )) -ge "$MAX_FREEZE" ]; then
    stop_vahan "frozen over $((MAX_FREEZE / 60)) min"
    NEXT_VAHAN_AT=$(( $(now) + RETRY_AFTER_USE ))
    log "next VAHAN try at $(date -d @"$NEXT_VAHAN_AT" '+%H:%M') (or: worker-ctl resume)"
    report waiting "phone was in use - next try $(date -d @"$NEXT_VAHAN_AT" '+%H:%M')"
  fi

  write_state "$screen"
  sleep "$TICK"
done
