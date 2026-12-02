#!/usr/bin/env bash
# dist/lambda.zip: the api package and its runtime dependencies, for the Lambda python3.14
# runtime on arm64 (Amazon Linux 2023, glibc 2.34). Follows uv's "Using uv with AWS Lambda".
#
# lancedb (the local twin) and faker (the corpus generator) are pruned: the handler never imports
# them (packages/api/tests/test_lambda_handler.py checks), and with them the zip would pass
# Lambda's 250 MB unzipped limit. Staging happens in a fresh temp directory, so nothing in the
# repo is deleted.
set -euo pipefail
cd "$(dirname "$0")/.."

staging="$(mktemp -d)"
uv export --package api --frozen --no-dev --no-editable --no-hashes --no-header \
  --prune lancedb --prune faker --quiet --output-file "$staging/requirements.txt"
# --no-deps: the export is the complete, pinned set. Without it, installing the workspace
# packages resolves their declared dependencies again and brings the pruned ones back.
uv pip install --quiet --no-deps --no-installer-metadata --no-compile-bytecode \
  --python-platform aarch64-manylinux_2_34 --python 3.14 \
  --target "$staging/pkg" --requirements "$staging/requirements.txt"

mkdir -p dist
(cd "$staging/pkg" && zip -qr -X "$staging/lambda.zip" .)
mv "$staging/lambda.zip" dist/lambda.zip

unzipped_mb=$(du -sm "$staging/pkg" | cut -f1)
zipped_mb=$(du -sm dist/lambda.zip | cut -f1)
echo "dist/lambda.zip: ${zipped_mb} MB zipped, ${unzipped_mb} MB unzipped (Lambda allows 250)"
if (( unzipped_mb >= 250 )); then
  echo "too large for Lambda" >&2
  exit 1
fi
