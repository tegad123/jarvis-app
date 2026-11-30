#!/usr/bin/env bash
# Capture the App Store screenshots from the debug preview mode.
#
# The app has to be a Debug build already installed on a booted 6.9-inch
# simulator (iPhone 17 Pro Max, or iPhone 16 Pro Max if that runtime is the
# one installed). LaunchPreview only exists in Debug builds. Each launch
# opens one numbered preview from ios/JarvisApp/JarvisApp/Preview/Previews.swift
# on invented rows. Nothing here signs in, and nothing talks to a tenant.
#
# From the repo root, on a Mac:
#
#   # 1. Boot a 6.9-inch phone. The App Store slot is 1320 x 2868.
#   xcrun simctl list devices available | grep -E 'iPhone (17|16) Pro Max'
#   xcrun simctl boot "iPhone 17 Pro Max"
#   open -a Simulator
#
#   # 2. Install a Debug build. The scheme and the bundle id stay JarvisApp
#   #    and com.34dev.jarvis. The name under the icon is Yamin.
#   xcodebuild -project ios/JarvisApp/JarvisApp.xcodeproj -scheme JarvisApp \
#     -configuration Debug -destination 'platform=iOS Simulator,name=iPhone 17 Pro Max' \
#     -derivedDataPath build/DerivedData build
#   APP="$(find build/DerivedData -path '*Debug-iphonesimulator/JarvisApp.app' -type d | head -1)"
#   xcrun simctl install booted "$APP"
#
#   # 3. A clean status bar, then one PNG per screen.
#   ios/reference/screenshots.sh
#
# If "iPhone 17 Pro Max" is not installed, use "iPhone 16 Pro Max". Both are
# the 6.9-inch class. The PNGs land in ios/reference/screenshots/.
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$root/ios/reference/screenshots}"
mkdir -p "$out"

xcrun simctl status_bar booted override \
  --time "9:41" --batteryState charged --batteryLevel 100 \
  --cellularMode active --cellularBars 4 --wifiBars 3

# number, then the file name. 19 is the owner (delete the team). 19m is a
# member (delete your account). The thread title still reads "Ask Jarvis"
# where the server names it, except the direct line, which the app shows
# as "Ask Yamin".
screens=(
  "00:00-connect"
  "01:01-sign-in"
  "04:04-home"
  "06:06-ask"
  "10:10-activity"
  "13:13-tasks"
  "15:15-leads"
  "19:19-settings-owner"
  "19m:19m-settings-member"
)

for item in "${screens[@]}"; do
  number="${item%%:*}"
  name="${item#*:}"
  xcrun simctl terminate booted com.34dev.jarvis >/dev/null 2>&1 || true
  xcrun simctl launch booted com.34dev.jarvis -JarvisPreview "$number" >/dev/null
  sleep 2
  xcrun simctl io booted screenshot "$out/${name}.png"
  echo "wrote $out/${name}.png"
done
