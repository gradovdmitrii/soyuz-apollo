#!/bin/sh
set -eu
cd "$CI_PROJECT_DIR/publish"
python3 -B verify-kit.py
tag=v0.6.1-rc.3
releases="$CI_API_V4_URL/projects/$CI_PROJECT_ID/releases"
registry="$CI_API_V4_URL/projects/$CI_PROJECT_ID/packages/generic/soyuz-apollo/0.6.1-rc.3"
temp=$(mktemp -d)
set -- soyuz-apollo-0.6.1-rc.3.zip soyuz-apollo-0.6.1-rc.3.zip.sha256 sa-embassy-bridge-0.4.0-rc.1.zip sa-embassy-bridge-0.4.0-rc.1.zip.sha256
for asset do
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
  200) python3 - "$temp/existing-release" <<'PY'
import json, os, sys
from pathlib import Path
r=json.loads(Path(sys.argv[1]).read_text())
assert r['commit']['id']==os.environ['CI_COMMIT_SHA']
PY
    ;;
  404)
    python3 - "$temp/release.json" "$tag" "$registry" "$@" <<'PY'
import json, os, sys
from pathlib import Path
out, tag, registry, *names = sys.argv[1:]
payload=dict(name="Soyuz-Apollo Cloud Santa – 0.6.1-rc.3 / Cloud Bridge 0.4.0-rc.1",tag_name=tag,ref=os.environ["CI_COMMIT_SHA"],description=Path("notes.md").read_text(encoding="utf8"),assets={"links":[dict(name=n,url=registry+"/"+n,direct_asset_path="/"+n,link_type="package") for n in names]})
Path(out).write_text(json.dumps(payload),encoding="utf8")
PY
    curl --fail --silent --show-error --max-time 40 --header "JOB-TOKEN: $CI_JOB_TOKEN" --header 'Content-Type: application/json' --data-binary "@$temp/release.json" "$releases" --output "$temp/release-result"
    ;;
  *) echo "Release lookup failed: $code"; exit 1 ;;
esac
for asset do
    curl --fail --silent --show-error --location --max-time 45 --output "$temp/roundtrip" "$releases/$tag/downloads/$asset"
    cmp "$asset" "$temp/roundtrip"
done
echo "All four public assets match verified local bytes."
