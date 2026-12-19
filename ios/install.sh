#!/bin/bash
# coding: utf-8
# 用 Xcode 中已登录的开发团队给应用和键盘一起签名。
set -euo pipefail
cd "$(dirname "$0")"
device=${1:-Sparv}
# macOS 可能只禁止资源编译器访问下载目录。此时在临时目录构建同一份工程。
if ! xcrun actool --print-asset-tag-combinations --output-format xml1 "$PWD/App/Assets.xcassets" >/dev/null; then
    echo "资源编译器无法直接读取工程，改用临时目录构建。"
    workspace=$(mktemp -d)
    trap 'rm -rf -- "$workspace"' EXIT
    cp -R App Keyboard Shared CapsWriter.xcodeproj "$workspace/"
    if [[ -f Signing.local.xcconfig ]]; then
        cp Signing.local.xcconfig "$workspace/"
    fi
    cd "$workspace"
fi
settings=(build)
if [[ -n "${DEVELOPMENT_TEAM:-}" ]]; then
    settings+=("DEVELOPMENT_TEAM=$DEVELOPMENT_TEAM")
elif [[ -f Signing.local.xcconfig ]]; then
    settings+=(-xcconfig Signing.local.xcconfig)
fi
xcodebuild -project CapsWriter.xcodeproj -scheme CapsWriter -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath build -allowProvisioningUpdates \
    "${settings[@]}"
app=build/Build/Products/Release-iphoneos/CapsWriter.app
test -f "$app/PlugIns/CapsWriterKeyboard.appex/Capture.html"
codesign --verify --deep --strict "$app"
xcrun devicectl device install app --device "$device" "$app"
bundle=$(plutil -extract CFBundleIdentifier raw "$app/Info.plist")
xcrun devicectl device info apps --device "$device" --bundle-id "$bundle"
