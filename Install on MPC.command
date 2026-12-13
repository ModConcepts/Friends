#!/bin/bash
# Install Friends on the MPC with the SDK's mpc_remote.py (developer mode).
# It only writes inside the drive's "VST2 Plugins" folder. If the MPC asks for a password,
# it is asked for here and never saved (press Return if you log in with an SSH key).
# Set MPC_IP if your MPC is not at the address below, and MPC_DRIVE for the drive to install on
# (1 is usually the internal drive; plugins can't run from a drive the MPC mounts noexec).
MPC_IP="${MPC_IP:-192.168.1.155}"
MPC_DRIVE="${MPC_DRIVE:-1}"
SDK="${MPC_SDK:-$HOME/Documents/mpc-plugin-builder-sdk-main}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PLUGIN="$HERE/build/ModConcepts - VST - Friends"
cd "$SDK" || { echo "SDK not found at $SDK"; read -r -p "Press Return to close." _; exit 1; }
[ -f "$PLUGIN/plugin.json" ] || { echo "Friends is not built yet: run ./build.sh in $HERE first."; read -r -p "Press Return to close." _; exit 1; }

read -r -s -p "MPC password (press Return if it has none or you use a key): " pw; echo
[ -n "$pw" ] && export MPC_SSH_PASSWORD="$pw"
python3 tools/mpc_remote.py "$MPC_IP" --drive "$MPC_DRIVE" update "$PLUGIN" --yes 2>/dev/null || python3 tools/mpc_remote.py "$MPC_IP" --drive "$MPC_DRIVE" add "$PLUGIN"
status=$?
echo
if [ $status -eq 0 ]; then
  echo "The MPC only finds new plugins when its app starts."
  read -r -p "Restart the MPC app now? Save your project on the MPC first: unsaved work is lost. [y/N] " a
  case "$a" in y|Y) python3 tools/mpc_remote.py "$MPC_IP" restart --yes ;; *) echo "Not restarted. Power the MPC off and on when you are ready." ;; esac
fi
unset MPC_SSH_PASSWORD pw
read -r -p "Done. Press Return to close." _
