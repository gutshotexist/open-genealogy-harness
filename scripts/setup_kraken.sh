#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
KRAKEN_VENV="${PROJECT_ROOT}/.venv-kraken"
MODEL_DIR="${PROJECT_ROOT}/models/kraken/party-multilingual-20642057"
MODEL_PATH="${MODEL_DIR}/model.safetensors"
MODEL_URL="https://zenodo.org/api/records/20642057/files/model.safetensors/content"
MODEL_MD5="cf165e67061d492b72f600a6a72b7c61"
PARTY_COMMIT="c2589b1b515ed690f883c6afaef6c01ce29bf72d"

command -v uv >/dev/null || {
  echo "uv is required: https://docs.astral.sh/uv/" >&2
  exit 1
}
command -v curl >/dev/null || {
  echo "curl is required" >&2
  exit 1
}

if [[ ! -x "${KRAKEN_VENV}/bin/python" ]]; then
  uv venv --python 3.10 "${KRAKEN_VENV}"
fi

uv pip install --python "${KRAKEN_VENV}/bin/python" \
  --index-url https://download.pytorch.org/whl/cpu \
  "torch==2.10.0+cpu" "torchvision==0.25.0+cpu"
uv pip install --python "${KRAKEN_VENV}/bin/python" "kraken==7.0.2"
uv pip install --python "${KRAKEN_VENV}/bin/python" \
  "git+https://github.com/mittagessen/party.git@${PARTY_COMMIT}"

mkdir -p "${MODEL_DIR}"
if ! printf '%s  %s\n' "${MODEL_MD5}" "${MODEL_PATH}" | md5sum --check --status; then
  curl --fail --location --continue-at - "${MODEL_URL}" --output "${MODEL_PATH}"
fi
printf '%s  %s\n' "${MODEL_MD5}" "${MODEL_PATH}" | md5sum --check

"${PROJECT_ROOT}/scripts/kraken_wrapper.sh" --version
echo "Kraken model ready: ${MODEL_PATH}"
