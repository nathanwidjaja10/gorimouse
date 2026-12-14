#!/bin/bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
APP_NAME="AutoScreenshot"
APP_BUNDLE="$DIR/$APP_NAME.app"
CONTENTS="$APP_BUNDLE/Contents"
MACOS="$CONTENTS/MacOS"
RESOURCES="$CONTENTS/Resources"

echo "==> Cleaning the previous build..."
rm -rf "$APP_BUNDLE"

echo "==> Creating the $APP_NAME.app bundle structure..."
mkdir -p "$MACOS"
mkdir -p "$RESOURCES"

echo "==> Compiling the Swift sources..."
swiftc -O "$DIR/Sources/AutoScreenshotApp.swift" \
    -o "$MACOS/$APP_NAME" \
    -parse-as-library

echo "==> Copying Info.plist and AppIcon..."
cp "$DIR/Resources/Info.plist" "$CONTENTS/Info.plist"
if [ -f "$DIR/Resources/AppIcon.icns" ]; then
    cp "$DIR/Resources/AppIcon.icns" "$RESOURCES/AppIcon.icns"
fi

chmod +x "$MACOS/$APP_NAME"

echo "==> Done! $APP_NAME.app was created at:"
echo "    $APP_BUNDLE"
