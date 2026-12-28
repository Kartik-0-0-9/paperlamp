#!/usr/bin/env bash
# Installs Paperlamp into this folder only. It never asks for your password.
# To uninstall: delete this folder, ~/.config/paperlamp and ~/.local/share/paperlamp
set -u
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" || exit 1

stop() { printf '\n%s\n' "$1"; exit 1; }

command -v python3 >/dev/null || stop "Python 3 is missing. Run:  sudo apt install python3 python3-venv     then run this again."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || stop "Your Python is $(python3 -V 2>&1 | cut -d' ' -f2). Paperlamp needs 3.10 or newer, which Ubuntu 22.04 and later have."
python3 -c 'import ensurepip, venv' 2>/dev/null || stop "One Ubuntu package is missing. Run:  sudo apt install python3-venv     then run this again."

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c '' 2>/dev/null; then
  echo "Making a private Python folder (.venv)..."
  python3 -m venv --clear .venv || stop "That didn't work. Run:  sudo apt install python3-venv     then run this again."
fi
echo "Downloading what Paperlamp needs (about 150 MB). This can take a few minutes..."
.venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade pip
.venv/bin/python -m pip install --quiet --disable-pip-version-check --only-binary :all: -r requirements.txt \
  || stop "The download failed. Check your internet connection, then run this again. Nothing outside this folder was changed."
if ! why=$(.venv/bin/python -c 'import skia' 2>&1); then
  case "$why" in
    *".so"*) stop "Ubuntu's graphics libraries are missing. Run:  sudo apt install libegl1 libgl1 libfontconfig1     then run this again." ;;
    *) stop "The drawing library doesn't start here: $(printf '%s' "$why" | tail -n 1)" ;;
  esac
fi
chmod +x paperlamp

if [ -t 0 ] && [ ! -f "$HOME/.local/share/paperlamp/voices/voices-v1.0.bin" ]; then
  printf '\nThe basic voice sounds robotic. Download the natural one now (about 140 MB)? [Y/n] '
  read -r yes
  case "$yes" in [nN]*) echo "Later is fine:  ./paperlamp voice" ;; *) ./paperlamp voice ;; esac
fi

printf '\nInstalled. Now:\n  1. Add your free Google key:  ./paperlamp key\n  2. Open Paperlamp:           ./paperlamp\n\nThe sample plays without a key. If something is wrong:  ./paperlamp check\n'
