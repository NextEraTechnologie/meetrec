#!/bin/sh
# Compile le programme de capture du son système : macos/audiotap/meetrec-audiotap (macOS 13+, Xcode ou Command Line Tools).
set -e
cd "$(dirname "$0")"
swiftc -O -o meetrec-audiotap main.swift \
  -framework ScreenCaptureKit -framework CoreMedia -framework AVFoundation -framework Foundation
echo "construit : $(pwd)/meetrec-audiotap"
