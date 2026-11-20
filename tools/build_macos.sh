#!/bin/sh
# Construit build/MeetRec-<version>-macos-arm64.dmg (sur un Mac, Apple Silicon).
# Prérequis : uv sync ; Xcode ou Command Line Tools (swiftc, iconutil, hdiutil).
# Signature (facultative, sinon signature ad hoc : l'application se lance par clic droit → Ouvrir) :
#   MACOS_CODESIGN_IDENTITY="Developer ID Application: Nom (ÉQUIPE)"
# Notarisation (facultative, après signature) : APPLE_ID, APPLE_TEAM_ID, APPLE_APP_PASSWORD
set -e
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python}"
VERSION=$($PYTHON -c "import re;print(re.search(r'__version__ = \"([^\"]+)\"', open('meetrec/__init__.py').read()).group(1))")
ARCH=$(uname -m); [ "$ARCH" = "arm64" ] || ARCH=x86_64
echo "MeetRec $VERSION ($ARCH)"

sh macos/audiotap/build.sh

# icône
rm -rf build/icon.iconset && mkdir -p build/icon.iconset
for s in 16 32 64 128 256 512; do
  sips -z $s $s meetrec/server/web/icon-512.png --out build/icon.iconset/icon_${s}x${s}.png >/dev/null
done
iconutil -c icns build/icon.iconset -o installer/meetrec.icns

$PYTHON -m PyInstaller installer/meetrec-mac.spec --noconfirm --distpath build/dist --workpath build/work

APP=build/dist/MeetRec.app
if [ -n "$MACOS_CODESIGN_IDENTITY" ]; then
  codesign --force --deep --options runtime --timestamp --entitlements installer/entitlements.plist \
    --sign "$MACOS_CODESIGN_IDENTITY" "$APP"
else
  codesign --force --deep --sign - "$APP"
fi

STAGE=build/dmg && rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/" && ln -s /Applications "$STAGE/Applications"
DMG="build/MeetRec-$VERSION-macos-$ARCH.dmg"
rm -f "$DMG"
hdiutil create -volname "MeetRec $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG"

if [ -n "$MACOS_CODESIGN_IDENTITY" ] && [ -n "$APPLE_ID" ]; then
  codesign --force --sign "$MACOS_CODESIGN_IDENTITY" "$DMG"
  xcrun notarytool submit "$DMG" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD" --wait
  xcrun stapler staple "$DMG"
fi
ls -lh "$DMG"