#!/bin/zsh
# Builds GoriMouse.app into ~/Applications (ad-hoc signed). Run again after changing a .swift file;
# the services config needs no rebuild. Icons: run icon/make_icons.py first if source.webp changed.
# Pass an output directory as $1 to build somewhere else (used for tests).
set -e
cd "$(dirname "$0")"
APP="${1:-$HOME/Applications}/GoriMouse.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp icon/AppIcon.icns icon/menubar.png icon/menubar-alarm.png "$APP/Contents/Resources/"
swiftc -O -swift-version 5 main.swift Core.swift Panel.swift -o "$APP/Contents/MacOS/GoriMouse" \
  -framework Cocoa -framework WebKit -framework SwiftUI -framework Combine
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>io.github.nathanwidjaja10.gorimouse</string>
  <key>CFBundleName</key><string>GoriMouse</string>
  <key>CFBundleDisplayName</key><string>GoriMouse</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleExecutable</key><string>GoriMouse</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>LSUIElement</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
codesign --force --sign - "$APP"
echo "Built $APP"
