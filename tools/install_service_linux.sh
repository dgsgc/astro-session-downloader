#!/bin/sh
# Install Astro Session Downloader on Linux or a Raspberry Pi, and start it at boot.
#
#   tools/install_service_linux.sh            install and start (asks whether other computers
#                                             on your network may open the settings page)
#   tools/install_service_linux.sh --lan      ... and set it up from other computers (no question)
#   tools/install_service_linux.sh --local    ... and only from this computer (no question)
#   tools/install_service_linux.sh --remove   stop and remove (settings and frames are kept)
#
# Run it from the downloaded folder, as the user who should own the downloads (not root). It puts
# the Python packages in a virtual environment inside this folder (.venv), so nothing is installed
# system-wide (Raspberry Pi OS and Debian don't allow pip outside one), and runs the downloader as a
# systemd user service that starts at boot, even with nobody logged in.
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
venv=$here/.venv
service=astro-session-downloader
unit=$HOME/.config/systemd/user/$service.service
py=${PYTHON:-python3}
port=8090

say() { printf '%s\n' "$*"; }
fail() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }

if [ "$(id -u)" = 0 ]; then
  fail "run this as your normal user, not with sudo (it asks for sudo itself if it needs it)"
fi

if [ "${1-}" = "--remove" ]; then
  systemctl --user disable --now "$service" 2>/dev/null || true
  rm -f "$unit"
  systemctl --user daemon-reload 2>/dev/null || true
  rm -rf "$venv"
  say "Removed the downloader and its Python packages. Your settings (~/.config/$service)"
  say "and your downloaded frames are kept; delete the settings folder too if you don't want them."
  exit 0
fi

# --- which computers may set it up ---------------------------------------------------------------
lan=""
case "${1-}" in
  --lan) lan=yes ;;
  --local) lan=no ;;
  "") ;;
  *) fail "unknown option ${1}: use --lan, --local or --remove" ;;
esac
headless=yes
if [ -n "${DISPLAY-}" ] || [ -n "${WAYLAND_DISPLAY-}" ]; then headless=no; fi
if [ -z "$lan" ]; then
  if [ "$headless" = yes ]; then default=Y; hint="Y/n"; else default=N; hint="y/N"; fi
  if [ -t 0 ]; then
    say "Set it up from other computers on your network (a phone, laptop or desktop browser)?"
    say "Choose yes if this computer has no screen, as on most Raspberry Pis. Anyone on your"
    say "network could then change its settings, so only do this on a network you trust."
    printf 'Allow it? [%s] ' "$hint"
    read -r answer || answer=""
  else
    answer=""
  fi
  case "${answer:-$default}" in
    [Yy]*) lan=yes ;;
    *) lan=no ;;
  esac
fi

# --- Python and its packages ---------------------------------------------------------------------
"$py" -c 'import sys; assert sys.version_info >= (3, 11)' 2>/dev/null \
  || fail "needs Python 3.11 or later (Raspberry Pi OS Bookworm or newer has it). Found: $("$py" --version 2>&1 || echo none)"
make_venv() { rm -rf "$venv"; "$py" -m venv "$venv" >/dev/null 2>&1; }
if [ ! -x "$venv/bin/python" ]; then
  say "Making a Python environment in $venv"
  if ! make_venv; then
    # Debian, Ubuntu and Raspberry Pi OS keep this part of Python in a separate package.
    if command -v apt-get >/dev/null 2>&1; then
      say "Installing Python's virtual environment package (python3-venv); it may ask for your password"
      sudo apt-get install -y python3-venv >/dev/null \
        || { sudo apt-get update >/dev/null && sudo apt-get install -y python3-venv >/dev/null; } || true
    fi
    make_venv || {
      rm -rf "$venv"
      fail "Python can't make a virtual environment. Install it with: sudo apt install python3-venv"
    }
  fi
fi
say "Installing the Python packages (a few minutes on a Raspberry Pi Zero)"
"$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$here/requirements.txt" \
  || fail "the packages didn't install (see above). Check the internet connection and try again."
"$venv/bin/python" -c 'import asd.web, smbclient' || fail "the downloader doesn't start (see above)"

# --- settings: who may open the page; no desktop alerts without a screen ------------------------
cd "$here"
"$venv/bin/python" - "$lan" "$headless" <<'PY'
import os, sys
from asd import config as c
lan, headless = sys.argv[1] == "yes", sys.argv[2] == "yes"
d = c.default_dir()
os.makedirs(d, exist_ok=True)
path = os.path.join(d, "config.toml")
new = not os.path.exists(path)
cfg = c.Config() if new else c.load(path)
cfg.web.host = "0.0.0.0" if lan else "127.0.0.1"
cfg.web.changes_from_lan = lan
if new and headless:
    cfg.notify.desktop = False
c.save(cfg, path)
print(("Made" if new else "Updated") + " the settings: " + path)
PY
port=$("$venv/bin/python" -c "from asd import config as c; import os; print(c.load(os.path.join(c.default_dir(), 'config.toml')).web.port)")

# --- start at boot -----------------------------------------------------------------------------
mkdir -p "$(dirname "$unit")"
cat > "$unit" <<EOF
[Unit]
Description=Astro Session Downloader
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$here
ExecStart=$venv/bin/python -m asd serve --no-browser
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable "$service" >/dev/null 2>&1
systemctl --user restart "$service"
# Keep it running when nobody is logged in (needed on a Pi without a screen).
if ! loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q yes; then
  loginctl enable-linger "$(id -un)" 2>/dev/null || sudo loginctl enable-linger "$(id -un)" \
    || say "To keep it running after you log out: sudo loginctl enable-linger $(id -un)"
fi

sleep 3
if ! systemctl --user is-active --quiet "$service"; then
  fail "it didn't start. See: journalctl --user -u $service"
fi
say ""
say "Running, and it starts by itself at boot."
if [ "$lan" = yes ]; then
  ip=$(hostname -I 2>/dev/null | awk '{print $1}')
  say "Set it up from any browser on your network:"
  say "  http://$(hostname).local:$port"
  [ -n "$ip" ] && say "  http://$ip:$port"
else
  say "Set it up in a browser on this computer: http://localhost:$port"
fi
say "To remove it: tools/install_service_linux.sh --remove"
