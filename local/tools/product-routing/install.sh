#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd -P)"
if [[ $# == 1 && $1 == --check ]]; then
  exec python3 -B -m unittest discover -s "$root/tests"
fi
printf 'Usage: %s --check\n' "$0" >&2
exit 2
