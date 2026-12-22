#!/usr/bin/env bash
# Provider-neutral stage runner wrapping shared/scripts/stage_contract.py (#56, #57).
# Usage: run_stage.sh --episode DIR --stage NAME --capability cpu|gpu-optional|network \
#                     --input PATH [--input PATH ...] --output PATH [--output PATH ...] \
#                     [--profile profile.local.yaml] --cmd 'COMMAND'
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$HERE/../../.." && pwd)"
exec python3 "$REPO_ROOT/shared/scripts/stage_contract.py" run "$@"
