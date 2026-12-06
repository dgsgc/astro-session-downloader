#!/bin/zsh
# Start Astro Session Downloader at login on a Mac (a LaunchAgent), and keep it running.
# For running from source; the Mac app does this itself.
#
#   tools/install_service_mac.sh            install and start
#   tools/install_service_mac.sh --remove   stop and remove
set -eu
here=${0:A:h:h}
label=io.github.dgsgc.astro-session-downloader
plist=$HOME/Library/LaunchAgents/$label.plist
domain=gui/$(id -u)
py=${PYTHON:-$(command -v python3)}
logs=$HOME/Library/Logs/Astro\ Frame\ Downloader

if [[ ${1-} == --remove ]]; then
  launchctl bootout $domain/$label 2>/dev/null || true
  rm -f $plist
  print "Removed. Your settings and downloaded frames are kept."
  exit 0
fi

"$py" -c 'import sys; assert sys.version_info >= (3, 11)' 2>/dev/null \
  || { print -u2 "Needs Python 3.11 or later (found: $py)"; exit 1 }
mkdir -p $HOME/Library/LaunchAgents $logs
cat > $plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>$py</string><string>-m</string><string>asd</string><string>serve</string></array>
  <key>WorkingDirectory</key><string>$here</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$logs/service.log</string>
  <key>StandardErrorPath</key><string>$logs/service.log</string>
</dict>
</plist>
EOF
plutil -lint -s $plist
launchctl bootout $domain/$label 2>/dev/null || true
launchctl bootstrap $domain $plist
print "Running. Settings page: http://localhost:8090"
print "If the download folder is on an external drive, a background Python may be silently refused access"
print "(\"macOS blocked access\" in the status). Then add $py to System Settings > Privacy & Security >"
print "Full Disk Access. The Mac app avoids this: it asks for access itself."
