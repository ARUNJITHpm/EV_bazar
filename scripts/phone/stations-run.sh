#!/data/data/com.termux/files/usr/bin/bash
# Weekly station scrape on the phone (pulse + goec + zeon, anonymous public feeds).
# Reuses the ~/vahan tree (app package + scripts already there). Writes the merged
# JSON to /sdcard/Download/stations/<date>/ for the laptop to pull + ingest with
# scripts/load_chargers.py. No DB, no browser, no token - pure httpx.
# Scheduled by cron: 30 6 * * 0  (Sundays 06:30, after the VAHAN 02:00-06:00 window).
export PATH=/data/data/com.termux/files/usr/bin:$PATH
export PYTHONPATH=/data/data/com.termux/files/home/vahan
S=/sdcard/Download/stations
TS=$(date '+%Y%m%d')
mkdir -p "$S"
cd "$HOME/vahan" || exit 1
{
  echo "===== stations run $(date '+%F %T') ====="
  # pulse's public endpoint was disabled upstream on 2026-12-17 (HTTP 500
  # "The endpoint has been disabled. Enable it using the API and retry"), so we
  # skip it and refresh goec + zeon only. If pulse access returns, drop a fresh
  # pulse_raw.json here and remove --skip-pulse (or the empty-file line below).
  [ -f pulse_raw.json ] || echo '[]' > pulse_raw.json
  python -u -m scripts.scrape_chargers --no-db --skip-pulse
  rc=$?
  echo "scrape exit $rc"
  if [ "$rc" -eq 0 ]; then
    mkdir -p "$S/$TS"
    cp -f chargers_*.json pulse_raw.json "$S/$TS/" 2>/dev/null
    n=$(python -c "import json;print(len(json.load(open('chargers_all.json'))['chargers']))" 2>/dev/null)
    echo "copied outputs to $S/$TS  (chargers_all: ${n:-?})"
    command -v termux-notification >/dev/null && \
      termux-notification --title "Stations scrape done" --content "${n:-?} chargers -> $S/$TS" 2>/dev/null
  fi
  echo "===== end $(date '+%F %T') ====="
} >> "$S/run.log" 2>&1
