#!/usr/bin/env bash
# Type-check the radio layer (src/radio_lora.cpp) against RadioLib 8.0.0 for both radio chips.
# Not a hardware test: it only proves the code matches the library's API.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
fw="$here/../.."
rl="${RADIOLIB_DIR:-$here/.deps/RadioLib}"
[[ -d "$rl/src" ]] || git clone --quiet --depth 1 --branch 8.0.0 https://github.com/jgromes/RadioLib "$rl"
for radio in SX1278 SX1262; do
  g++ -std=gnu++17 -fsyntax-only -Wall -Wextra -Werror -D ECOLINK_RADIO_$radio -I "$rl/src" "$fw/src/radio_lora.cpp"
  g++ -std=gnu++17 -fsyntax-only -D ECOLINK_RADIO_$radio -I "$rl/src" "$here/check.cpp"
  echo "$radio: radio layer matches the RadioLib 8.0.0 API"
done
