#!/bin/sh
# Build Couchly.app into ~/Applications and couchly-spaces into ~/.local/bin.
# Set COUCHLY_SIGN_IDENTITY to a certificate name (`security find-identity -v -p codesigning`)
# and macOS keeps the app's Accessibility permission across rebuilds. Without one the app is
# signed ad hoc, and the permission has to be given again after each build.
set -e
cd "$(dirname "$0")"
swift build -c release
APP="$HOME/Applications/Couchly.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/Couchly "$APP/Contents/MacOS/Couchly"
cp Info.plist "$APP/Contents/Info.plist"
[ -f AppIcon.icns ] && cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
cp logos/agent-*.png "$APP/Contents/Resources/"
IDENTITY="${COUCHLY_SIGN_IDENTITY:--}"
codesign --force --sign "$IDENTITY" "$APP"
mkdir -p "$HOME/.local/bin"
install -m 755 .build/release/couchly-spaces "$HOME/.local/bin/couchly-spaces"
codesign --force --sign "$IDENTITY" "$HOME/.local/bin/couchly-spaces"
echo "installed $APP and ~/.local/bin/couchly-spaces"
