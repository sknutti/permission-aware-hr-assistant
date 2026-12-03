#!/usr/bin/env bash
# dist/lambda.zip: the api package, its runtime dependencies and the rendered corpus, for the
# Lambda python3.14 runtime on arm64 (Amazon Linux 2023, glibc 2.34). Follows uv's "Using uv
# with AWS Lambda".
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
# --refresh-package: uv caches a local package's built wheel keyed on its pyproject.toml, not
# its source, so without it a code change ships the previous build (it did, 2026-12-02).
workspace=(api authz retrieval hr-synth)
uv pip install --quiet --no-deps --no-installer-metadata --no-compile-bytecode \
  "${workspace[@]/#/--refresh-package=}" \
  --python-platform aarch64-manylinux_2_34 --python 3.14 \
  --target "$staging/pkg" --requirements "$staging/requirements.txt"

# The zip must carry the code in the working tree, file for file.
for pkg in "${workspace[@]}"; do
  mod="${pkg//-/_}"
  if ! diff -rq -x __pycache__ "packages/${pkg}/src/${mod}" "$staging/pkg/${mod}" >/dev/null; then
    echo "staged ${mod} differs from packages/${pkg}/src/${mod}" >&2
    exit 1
  fi
done

# The source documents behind citations (GET /documents/{doc_id}), Markdown only, and the org
# for names in GET /employees: CORPUS_DIR and ORG_FILE in infra/lambda.tf point here. The
# .metadata.json sidecars stay out; OpenFGA holds the ACLs.
mkdir -p "$staging/pkg/corpus/docs"
cp corpus/docs/*.md "$staging/pkg/corpus/docs/"
cp corpus/org.json "$staging/pkg/corpus/org.json"

mkdir -p dist
# Reproducible: sorted entries, one fixed timestamp. The same tree gives the same zip, so a
# deploy with no code change leaves the Lambda alone (`zip` stamps each file's install time).
python3 - "$staging/pkg" "$staging/lambda.zip" <<'PY'
import os
import sys
import zipfile

root, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for top, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(top, name)
            info = zipfile.ZipInfo(os.path.relpath(path, root), date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if os.access(path, os.X_OK) else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as f:
                z.writestr(info, f.read())
PY
mv "$staging/lambda.zip" dist/lambda.zip

unzipped_mb=$(du -sm "$staging/pkg" | cut -f1)
zipped_mb=$(du -sm dist/lambda.zip | cut -f1)
echo "dist/lambda.zip: ${zipped_mb} MB zipped, ${unzipped_mb} MB unzipped (Lambda allows 250)"
if (( unzipped_mb >= 250 )); then
  echo "too large for Lambda" >&2
  exit 1
fi
