#!/usr/bin/env bash
# Збирає вміст шару Lambda: залежності з requirements.txt + CA-бандл RDS.
# Викликається з Terraform (data "external"), тому в stdout - лише JSON, решта - у stderr.
# Перезбирає лише при зміні requirements.txt (хеш зберігається поруч).
set -euo pipefail

FUNCTIONS_DIR="$(cd "$(dirname "$0")" && pwd)"
OUT_DIR="${1:?usage: build_layer.sh <out_dir> [python_version] [platform]}"
PY_VERSION="${2:-3.12}"
PLATFORM="${3:-manylinux2014_aarch64}"
REQ="$FUNCTIONS_DIR/requirements.txt"
CA_URL="https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem"

PYTHON="$(command -v python3)"
hash="$("$PYTHON" -c 'import hashlib,sys; print(hashlib.sha256((open(sys.argv[1],"rb").read()+sys.argv[2].encode())).hexdigest())' "$REQ" "$PY_VERSION/$PLATFORM")"

if [[ ! -f "$OUT_DIR/.hash" || "$(cat "$OUT_DIR/.hash")" != "$hash" || ! -f "$OUT_DIR/rds-ca/global-bundle.pem" ]]; then
  rm -rf "$OUT_DIR"
  mkdir -p "$OUT_DIR/python" "$OUT_DIR/rds-ca"
  "$PYTHON" -m pip install --quiet --disable-pip-version-check \
    -r "$REQ" --target "$OUT_DIR/python" \
    --platform "$PLATFORM" --implementation cp --python-version "$PY_VERSION" \
    --only-binary=:all: 1>&2
  curl -fsSL "$CA_URL" -o "$OUT_DIR/rds-ca/global-bundle.pem" 1>&2
  find "$OUT_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} + 1>&2
  echo "$hash" > "$OUT_DIR/.hash"
fi

printf '{"dir": "%s", "hash": "%s"}\n' "$OUT_DIR" "$hash"
