#!/usr/bin/env bash
# Build and run the host tests of the node core (no ESP32 needed).
# ArduinoJson: uses ARDUINOJSON_DIR if set, else the copy PlatformIO downloaded, else fetches it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
fw="$here/../.."
aj="${ARDUINOJSON_DIR:-}"
if [[ -z "$aj" ]]; then
  for c in "$fw"/.pio/libdeps/*/ArduinoJson "$here/.deps/ArduinoJson"; do
    [[ -d "$c/src" ]] && aj="$c" && break
  done
fi
if [[ -z "$aj" ]]; then
  git clone --quiet --depth 1 --branch v7.4.2 https://github.com/bblanchon/ArduinoJson "$here/.deps/ArduinoJson"
  aj="$here/.deps/ArduinoJson"
fi
out="$(mktemp -d)"
g++ -std=c++17 -O1 -g -Wall -Wextra -Werror -Wno-error=maybe-uninitialized -fsanitize=address,undefined \
  -I "$aj/src" -I "$fw/lib/ecolink_core/src" \
  "$fw/lib/ecolink_core/src/rf_codec.cpp" "$fw/lib/ecolink_core/src/node.cpp" "$here/test_main.cpp" \
  -o "$out/tests"
"$out/tests"
