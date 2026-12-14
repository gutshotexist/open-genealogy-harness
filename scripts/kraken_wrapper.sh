#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
KRAKEN_PYTHON="${PROJECT_ROOT}/.venv-kraken/bin/python"

if [[ ! -x "${KRAKEN_PYTHON}" ]]; then
  echo "Kraken Python is missing or not executable: ${KRAKEN_PYTHON}" >&2
  echo "Run ${PROJECT_ROOT}/scripts/setup_kraken.sh" >&2
  exit 1
fi

exec "${KRAKEN_PYTHON}" -m kraken.kraken "$@"

