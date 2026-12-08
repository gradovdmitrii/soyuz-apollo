#!/bin/sh
set -eu
cd "$CI_PROJECT_DIR/publish"
python3 materialize-cloud4.py
zip=soyuz-apollo-0.6.0-cloud.4.zip
manifest="$zip.sha256"
tag=v0.6.0-cloud.4
releases="$CI_API_V4_URL/projects/$CI_PROJECT_ID/releases"
registry="$CI_API_V4_URL/projects/$CI_PROJECT_ID/packages/generic/soyuz-apollo/0.6.0-cloud.4"
temp=$(mktemp -d)
printf '%s  %s\n' 22b9a69ef726044a03edb03decd41034f439e19f489c223dce8622ffa75ae729 "$zip" | sha256sum -c -
sha256sum -c "$manifest"
for asset in "$zip" "$manifest"; do
  code=$(curl --silent --show-error --location --max-time 45 --output "$temp/existing" --write-out '%{http_code}' "$registry/$asset")
  case "$code" in
    200) cmp "$asset" "$temp/existing" ;;
    404) curl --fail --silent --show-error --max-time 60 --header "JOB-TOKEN: $CI_JOB_TOKEN" --upload-file "$asset" "$registry/$asset" ;;
    *) echo "Package lookup failed: $code"; exit 1 ;;
  esac
  curl --fail --silent --show-error --location --max-time 45 --output "$temp/roundtrip" "$registry/$asset"
  cmp "$asset" "$temp/roundtrip"
done
code=$(curl --silent --show-error --max-time 30 --output "$temp/existing-release" --write-out '%{http_code}' "$releases/$tag")
case "$code" in
  200) echo 'Existing release found; verifying its immutable links.' ;;
  404)
    python3 - "$temp/release.json" "$tag" "$registry" "$zip" "$manifest" <<'PY'
import json, os, sys
from pathlib import Path
out, tag, registry, *names = sys.argv[1:]
description = Path("notes.md").read_text(encoding="utf-8")
payload = dict(name="Soyuz–Apollo 0.6.0-cloud.4 — тестовый выпуск",
               tag_name=tag, ref=os.environ["CI_COMMIT_SHA"], description=description,
               assets={"links":[dict(name=n, url=registry+"/"+n, direct_asset_path="/"+n, link_type="package") for n in names]})
Path(out).write_text(json.dumps(payload),encoding="utf-8")
PY
    curl --fail --silent --show-error --max-time 40 --header "JOB-TOKEN: $CI_JOB_TOKEN" --header 'Content-Type: application/json' --data-binary "@$temp/release.json" "$releases" --output "$temp/release-result"
    ;;
  *) echo "Release lookup failed: $code"; exit 1 ;;
esac
for asset in "$zip" "$manifest"; do
  curl --fail --silent --show-error --location --max-time 45 --output "$temp/roundtrip" "$releases/$tag/downloads/$asset"
  cmp "$asset" "$temp/roundtrip"
done
echo 'GitLab release assets match the verified candidate.'
