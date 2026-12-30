#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SWIFT_DIR="$ROOT/clients/macos-swift"
BUILD_OUT="$ROOT/dist"
APP="$BUILD_OUT/Meze.app"
INSTALL=0

for arg in "$@"; do
  if [[ "$arg" == "--install" ]]; then
    INSTALL=1
  fi
done

echo "[meze] Compiling Swift release binary from $SWIFT_DIR ..."
cd "$SWIFT_DIR"
swift build -c release
BIN="$(swift build -c release --show-bin-path)/MezeApp"

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/MezeApp"

if [[ -d "$SWIFT_DIR/Resources" ]]; then
  cp -R "$SWIFT_DIR/Resources/." "$APP/Contents/Resources/"
fi

if [[ -f "$ROOT/scripts/make-app-icon.swift" ]]; then
  ICONSET="$BUILD_OUT/AppIcon.iconset"
  rm -rf "$ICONSET"
  mkdir -p "$ICONSET"
  swift "$ROOT/scripts/make-app-icon.swift" "$BUILD_OUT/AppIcon-1024.png"
  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$BUILD_OUT/AppIcon-1024.png" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" "$BUILD_OUT/AppIcon-1024.png" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
  rm -rf "$ICONSET" "$BUILD_OUT/AppIcon-1024.png"
fi

cat > "$APP/Contents/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>MezeApp</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIdentifier</key><string>dev.hermes.meze</string>
  <key>CFBundleName</key><string>Meze</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>MEZE uses the microphone for local wake-word detection and full-duplex voice sessions.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>MEZE uses 100% on-device Speech Recognition for zero-token local wake-word detection (Hey Meze / Meza).</string>
</dict>
</plist>
PLIST

SIGN_ID="${MEZE_SIGN_IDENTITY:-}"
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Apple Development|Developer ID Application/{print $2; exit}' || true)"
fi
ENTITLEMENTS="$ROOT/scripts/Meze.entitlements"
ENT_ARGS=()
if [[ -f "$ENTITLEMENTS" ]]; then
  ENT_ARGS=(--entitlements "$ENTITLEMENTS")
fi

if [[ -n "$SIGN_ID" ]]; then
  echo "[meze] Signing with identity: $SIGN_ID (persistent macOS TCC permissions)"
  if ! codesign --force --deep --options runtime "${ENT_ARGS[@]}" --sign "$SIGN_ID" "$APP" 2>/dev/null; then
    echo "[meze] Keychain locked for '$SIGN_ID'; falling back to ad-hoc signature"
    codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
  fi
else
  echo "[meze] No Apple Developer identity found; using ad-hoc signature"
  codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
fi
echo "[meze] Built $APP"

if [[ "$INSTALL" -eq 1 ]]; then
  rm -rf "/Applications/Meze.app"
  cp -R "$APP" "/Applications/Meze.app"
  echo "[meze] Installed /Applications/Meze.app"
fi
