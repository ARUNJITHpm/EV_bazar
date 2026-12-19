#!/data/data/com.termux/files/usr/bin/bash
# One-time: set up the moto's jobs in Termux. Safe to re-run.
# Since 2026-12-19 there is no night window: ~/worker.sh runs VAHAN (and the
# weekly station scrape) whenever the phone is idle - screen off, on Wi-Fi -
# and freezes it the moment the screen comes on.
#
#   bash /sdcard/Download/vahan/install_schedule.sh
#
# Installs:
#   ~/vahan-night.sh                   - manual one-off run (old nightly entry point)
#   ~/worker.sh                        - the idle-time scheduler (scripts/phone/worker.sh)
#   crontab: no jobs (the worker schedules everything)
#   ~/vahan-keepalive.sh               - takes the Termux wake-lock, starts crond and
#                                        the worker if they are not running
#   ~/.termux/boot/10-vahan-crond      - Termux:Boot runs the keep-alive after a reboot
#   termux-job-scheduler job 4211      - Android runs the keep-alive every 15 min,
#                                        so a killed crond comes back on its own
#
# Why the wake-lock: without an open session or a lock, Termux is an "empty"
# process and Android kills it (and crond with it) - this is what stopped every
# night 2026-11-12..17. The lock keeps Termux a foreground service.
# Progress key: put the file "vahan-status" (URL=..., TOKEN=...) in
# /sdcard/Download/vahan/ before running; it is moved to ~/.vahan-status.
# Log: /sdcard/Download/vahan/install.log; keep-alive restarts: keepalive.log
set -eo pipefail
V=/sdcard/Download/vahan
exec > >(tee "$V/install.log") 2>&1
echo "== install $(date)"

command -v crond >/dev/null || pkg install -y cronie
command -v termux-notification >/dev/null || pkg install -y termux-api

mkdir -p ~/vahan && cp -r "$V/bundle/." ~/vahan/

# Console progress key: moved off shared storage into Termux's private home.
if [ -f "$V/vahan-status" ]; then
  mv -f "$V/vahan-status" ~/.vahan-status
  chmod 600 ~/.vahan-status
fi

cat > ~/vahan-night.sh <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
V=/sdcard/Download/vahan
export PREFIX=/data/data/com.termux/files/usr
export PATH="$PREFIX/bin:$PATH"
mkdir -p ~/vahan && cp -r "$V/bundle/scripts/vahan_phone_runner.py" ~/vahan/scripts/ 2>/dev/null
cd ~/vahan && exec python -u -m scripts.vahan_phone_runner --until 06:00 >> "$V/cron.log" 2>&1
EOF
chmod 700 ~/vahan-night.sh

# Needs: adb shell pm grant com.termux android.permission.DUMP  (screen state)
install -m 700 "$V/bundle/scripts/phone/worker.sh" ~/worker.sh
install -m 755 "$V/bundle/scripts/phone/worker-ctl" "$PREFIX/bin/worker-ctl"  # ssh moto worker-ctl status|resume|pause N

cat > ~/vahan-keepalive.sh <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
export PATH=/data/data/com.termux/files/usr/bin:$PATH
termux-wake-lock
# re-arm the 15-min watchdog job if Android dropped it (reboot / force-stop recovery)
if ! termux-job-scheduler --pending 2>/dev/null | grep -q "Pending Job 4211"; then
  termux-job-scheduler --job-id 4211 --script "$HOME/vahan-keepalive.sh" --period-ms 900000 --persisted true >/dev/null 2>&1
  echo "$(date '+%F %T') re-armed job 4211 (${1:-watchdog})" >> /sdcard/Download/vahan/keepalive.log
fi
if ! pgrep -x crond >/dev/null; then
  crond
  echo "$(date '+%F %T') crond was not running - started (${1:-watchdog job})" >> /sdcard/Download/vahan/keepalive.log
fi
# the idle-time worker (it exits at once if one is already running)
if [ -x "$HOME/worker.sh" ] && ! { [ -f "$HOME/.worker.pid" ] && kill -0 "$(cat "$HOME/.worker.pid")" 2>/dev/null; }; then
  nohup "$HOME/worker.sh" >/dev/null 2>&1 &
  echo "$(date '+%F %T') worker was not running - started (${1:-watchdog job})" >> /sdcard/Download/vahan/keepalive.log
fi
EOF
chmod 700 ~/vahan-keepalive.sh

crontab - <<EOF
PATH=/data/data/com.termux/files/usr/bin
EOF

mkdir -p ~/.termux/boot
cat > ~/.termux/boot/10-vahan-crond <<EOF
#!/data/data/com.termux/files/usr/bin/sh
$HOME/vahan-keepalive.sh boot
EOF
chmod 700 ~/.termux/boot/10-vahan-crond

termux-job-scheduler --cancel --job-id 4211 >/dev/null 2>&1 || true
termux-job-scheduler --job-id 4211 --script "$HOME/vahan-keepalive.sh" \
  --period-ms 900000 --persisted true

"$HOME/vahan-keepalive.sh" install

echo "== crontab"; crontab -l
echo "== crond running: $(pgrep -x crond >/dev/null && echo yes || echo NO)"
echo "== jobs"; termux-job-scheduler --pending || true
echo "== progress key: $([ -f ~/.vahan-status ] && echo installed || echo MISSING)"
echo "== plan"; cd ~/vahan && python -m scripts.vahan_phone_runner --plan
echo "== INSTALL DONE"
