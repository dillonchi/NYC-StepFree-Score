#!/usr/bin/env bash
# Double-click launcher for macOS. All logic lives in start.sh.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/start.sh" "$@"
