#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
HTR_VENV="${PROJECT_ROOT}/.venv-htr"
SEGMENT_VENV="${PROJECT_ROOT}/.venv-kraken"
TROCR_DIR="${PROJECT_ROOT}/models/htr/kansallisarkisto-cyrillic-large-handwritten"
CRNN_DIR="${PROJECT_ROOT}/models/htr/crnn-ctc-ukrainian"
TROCR_COMMIT="5c56397bde13f550d2ac07a7c7da61c247c17a79"
CRNN_COMMIT="651c53f7c197e21b87f7fa8ac3ebce2b6832350f"
TROCR_SHA256="499699ff58d6109830b8252f58a4a81385d1fbca958e61140790bee64d984df9"
CRNN_SHA256="6921f1a37d1399ed736ffa288688c7c4b20b27aaf1fce96ad01dea37aef8a292"

command -v uv >/dev/null || {
  echo "uv is required: https://docs.astral.sh/uv/" >&2
  exit 1
}
command -v curl >/dev/null || {
  echo "curl is required" >&2
  exit 1
}

download_file() {
  local url="$1"
  local output="$2"
  local temporary="${output}.part"
  if [[ -f "${output}" ]]; then
    return
  fi
  curl --fail --location --retry 4 --continue-at - \
    "${url}" --output "${temporary}"
  mv -- "${temporary}" "${output}"
}

download_verified() {
  local url="$1"
  local output="$2"
  local sha256="$3"
  local temporary="${output}.part"
  if printf '%s  %s\n' "${sha256}" "${output}" | sha256sum --check --status; then
    return
  fi
  if printf '%s  %s\n' "${sha256}" "${temporary}" | sha256sum --check --status; then
    mv -- "${temporary}" "${output}"
    return
  fi
  curl --fail --location --retry 4 --continue-at - \
    "${url}" --output "${temporary}"
  printf '%s  %s\n' "${sha256}" "${temporary}" | sha256sum --check
  mv -- "${temporary}" "${output}"
}

if [[ ! -x "${HTR_VENV}/bin/python" ]]; then
  uv venv --python 3.10 "${HTR_VENV}"
fi
uv pip install --python "${HTR_VENV}/bin/python" \
  --index-url https://download.pytorch.org/whl/cpu \
  "torch==2.10.0+cpu" "torchvision==0.25.0+cpu"
uv pip install --python "${HTR_VENV}/bin/python" \
  "transformers==4.57.6" "safetensors>=0.7,<0.8" "sentencepiece>=0.2,<0.3"

# Kraken's recognizer and Party model are not used here.  Only its open-source
# baseline segmenter turns a full page into line crops for the local TrOCR.
if [[ ! -x "${SEGMENT_VENV}/bin/kraken" ]]; then
  if [[ ! -x "${SEGMENT_VENV}/bin/python" ]]; then
    uv venv --python 3.10 "${SEGMENT_VENV}"
  fi
  uv pip install --python "${SEGMENT_VENV}/bin/python" \
    --index-url https://download.pytorch.org/whl/cpu \
    "torch==2.10.0+cpu" "torchvision==0.25.0+cpu"
  uv pip install --python "${SEGMENT_VENV}/bin/python" "kraken==7.0.2"
fi

mkdir -p "${TROCR_DIR}" "${CRNN_DIR}"
for filename in \
  config.json \
  generation_config.json \
  processor_config.json \
  tokenizer.json \
  tokenizer_config.json
do
  download_file \
    "https://huggingface.co/Kansallisarkisto/cyrillic-large-handwritten/resolve/${TROCR_COMMIT}/${filename}?download=true" \
    "${TROCR_DIR}/${filename}"
done
download_verified \
  "https://huggingface.co/Kansallisarkisto/cyrillic-large-handwritten/resolve/${TROCR_COMMIT}/model.safetensors?download=true" \
  "${TROCR_DIR}/model.safetensors" \
  "${TROCR_SHA256}"

for filename in model_config.json symbols.txt
do
  download_file \
    "https://huggingface.co/achimrabus/crnn-ctc-ukrainian/resolve/${CRNN_COMMIT}/${filename}?download=true" \
    "${CRNN_DIR}/${filename}"
done
download_verified \
  "https://huggingface.co/achimrabus/crnn-ctc-ukrainian/resolve/${CRNN_COMMIT}/best_model.pt?download=true" \
  "${CRNN_DIR}/best_model.pt" \
  "${CRNN_SHA256}"

printf '%s  %s\n' "${TROCR_SHA256}" "${TROCR_DIR}/model.safetensors" \
  | sha256sum --check
printf '%s  %s\n' "${CRNN_SHA256}" "${CRNN_DIR}/best_model.pt" \
  | sha256sum --check
"${SEGMENT_VENV}/bin/kraken" --version
echo "Local historical Cyrillic HTR is ready: ${TROCR_DIR}"
