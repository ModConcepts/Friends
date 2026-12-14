#!/usr/bin/env bash
# Build Friends.
#   ./build.sh            # MPC plugin folder (Akai's MPC Plugin SDK): parameters, skin, arm32 + arm64, validation
#   ./build.sh skin       # only the skin (skins/), then previews in build/previews/
#   ./build.sh preview    # PNG previews of the skin's pages (extra Name=value args set normalised parameters)
#   ./build.sh test       # the SDK host simulator at block sizes 32, 128 and 512
#   ./build.sh zip        # the release zip in dist/
#
# This folder is the SDK project (plugin.json, src/Friends.cpp). The skin is drawn from the
# parameter list the SDK writes (build/params.json), so a full build runs the SDK twice:
# once for the parameters, then again with the skin. Extra arguments for the SDK's build.py
# (for example --toolchain gcc) can be given in FRIENDS_BUILD_ARGS. Friends is MPC-only.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
MPC_SDK="${MPC_SDK:-$HOME/Documents/mpc-plugin-builder-sdk-main}"
need_sdk() {
  if [ ! -f "$MPC_SDK/tools/build.py" ]; then
    echo "Akai's MPC Plugin SDK not found at $MPC_SDK. Set MPC_SDK to where it is." >&2
    exit 1
  fi
}

want="${1:-all}"
[ $# -gt 0 ] && shift

sdk_build() {
  # shellcheck disable=SC2086
  python3 "$MPC_SDK/tools/build.py" "$ROOT" ${FRIENDS_BUILD_ARGS:-} "$@"
}

build_skin() {
  if [ ! -f "$ROOT/build/params.json" ]; then
    need_sdk
    sdk_build --no-validate
  fi
  python3 "$ROOT/design/build_skin.py"
}

preview() {
  python3 "$ROOT/design/preview_skin.py" "$ROOT/build/previews" "$@"
}

build_mpc() {
  need_sdk
  sdk_build --no-validate      # writes build/params.json
  python3 "$ROOT/design/build_skin.py"
  sdk_build
}

test_mpc() {
  need_sdk
  local sim="$MPC_SDK/.sdk-tools/host_sim"
  local lib="$ROOT/build/native/friends.dylib"
  [ -f "$lib" ] || lib="$ROOT/build/native/friends.so"
  if [ ! -x "$sim" ] || [ ! -f "$lib" ]; then
    echo "build.sh: run ./build.sh first (it builds the host simulator and the native library)." >&2
    exit 1
  fi
  local block
  for block in 32 128 512; do
    echo "== host_sim, block $block"
    "$sim" "$lib" test --notes 48,55,60,64 --seconds 6 --block "$block" --wav "$ROOT/build/test-$block.wav" || true
  done
}

zip_mpc() {
  need_sdk
  local tmp
  tmp="$(mktemp -d)"
  python3 "$MPC_SDK/tools/package.py" "$ROOT" --out "$tmp"
  # The Open MPC catalog reads an Akai SDK zip named *-mpc-sdk.zip with one top folder:
  # move the SDK's INSTALL.txt and README.md into the plugin folder.
  python3 - "$tmp" "$ROOT/dist" <<'PY'
import glob, os, sys, zipfile
tmp, out = sys.argv[1], sys.argv[2]
src = glob.glob(os.path.join(tmp, "*.zip"))[0]
os.makedirs(out, exist_ok=True)
dst = os.path.join(out, os.path.basename(src)[:-len(".zip")] + "-sdk.zip")
with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zo:
    names = zi.namelist()
    top = [n.split("/")[0] for n in names if " - VST - " in n.split("/")[0]][0]
    for info in zi.infolist():
        data = zi.read(info)
        name = info.filename if info.filename.startswith(top + "/") else top + "/" + info.filename
        info.filename = name
        zo.writestr(info, data)
print("dist/" + os.path.basename(dst))
PY
  rm -rf "$tmp"
}

case "$want" in
  all|mpc) build_mpc ;;
  skin) build_skin; preview ;;
  preview) preview "$@" ;;
  test) test_mpc ;;
  zip) zip_mpc ;;
  *) echo "usage: ./build.sh [mpc|skin|preview|test|zip]" >&2; exit 1 ;;
esac
