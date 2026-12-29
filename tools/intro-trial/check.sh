#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
cc -std=c11 -O2 -Wall -Wextra -Werror tools/intro-trial/video_planes_check.c -o "$out/check-planes"
"$out/check-planes"
cc -std=gnu11 -O2 -Wall -Wextra -Werror tools/intro-trial/flow_check.c -o "$out/check-flow"
python3 tools/intro-trial/check_image.py "$out/check-flow"
javac -encoding UTF-8 -d "$out" app/src/main/java/dev/torcharchive/game/PakChecks.java \
    game-patch/test/dev/torcharchive/game/PakChecksTest.java
java -cp "$out" dev.torcharchive.game.PakChecksTest
