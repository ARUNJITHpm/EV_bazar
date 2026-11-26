#!/data/data/com.termux/files/usr/bin/bash
# One-time: schedule the VAHAN runner in Termux on the phone (02:00-06:00 nightly).
# Safe to re-run.
#
#   bash /sdcard/Download/vahan/install_schedule.sh
#
# Installs:
#   ~/vahan-night.sh                   - what cron runs: syncs code, starts the runner
#   crontab: 02:00, 03:00, 04:00, 05:00 - later firings exit at once while one is
#                                        running; they rescue a night whose 02:00
#                                        was missed (phone off, Doze delay)
#   ~/vahan-keepalive.sh               - takes the Termux wake-lock and starts crond
#                                        if it is not running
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

cat > ~/vahan-keepalive.sh <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
export PATH=/data/data/com.termux/files/usr/bin:$PATH
termux-wake-lock
if ! pgrep -x crond >/dev/null; then
  crond
  echo "$(date '+%F %T') crond was not running - started (${1:-watchdog job})" >> /sdcard/Download/vahan/keepalive.log
fi
EOF
chmod 700 ~/vahan-keepalive.sh

crontab - <<EOF
PATH=/data/data/com.termux/files/usr/bin
0 2,3,4,5 * * * $HOME/vahan-night.sh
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
