#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/." && pwd)"
exec "${PYTHON_BIN:-python3}" "$root/scripts/rex_plugin.py" uninstall "$@"
