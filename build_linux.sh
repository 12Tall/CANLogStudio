#!/usr/bin/env bash
# Build CAN Log Studio for Linux x64 with Nuitka.
#   ./build_linux.sh            -> standalone folder + onefile binary
#   ./build_linux.sh standalone -> standalone folder only
# Output: build/standalone/CANLogStudio.dist/CANLogStudio and build/onefile/CANLogStudio
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-all}"
PY="${PYTHON:-python3}"
"$PY" scripts/collect_licenses.py

COMMON=(
  --enable-plugin=pyside6
  --include-qt-plugins=sensible,platforms,imageformats,iconengines,platformthemes,xcbglintegrations,wayland-shell-integration,wayland-graphics-integration-client,wayland-decoration-client,platforminputcontexts
  --include-data-dir=resources=resources
  --include-data-files=THIRD_PARTY_NOTICES.md=THIRD_PARTY_NOTICES.md
  --include-data-dir=LICENSES=LICENSES
  --include-package=can.io
  --nofollow-import-to=pytest
  --nofollow-import-to=tests
  --output-filename=CANLogStudio
  --product-name="CAN Log Studio"
  --product-version=1.0.0
  --assume-yes-for-downloads
  --remove-output
)

if [[ "$MODE" == "all" || "$MODE" == "standalone" ]]; then
  "$PY" -m nuitka --mode=standalone "${COMMON[@]}" --output-dir=build/standalone main.py
  rm -rf build/standalone/CANLogStudio.dist
  mv build/standalone/main.dist build/standalone/CANLogStudio.dist
fi
if [[ "$MODE" == "all" || "$MODE" == "onefile" ]]; then
  "$PY" -m nuitka --mode=onefile "${COMMON[@]}" --output-dir=build/onefile main.py
fi
echo "Build finished."
