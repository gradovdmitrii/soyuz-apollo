#!/bin/sh
set -eu
cd "$CI_PROJECT_DIR/publish"
python3 materialize-cloud4.py
zip=soyuz-apollo-0.6.0-cloud.4.zip
printf '%s  %s\n' 22b9a69ef726044a03edb03decd41034f439e19f489c223dce8622ffa75ae729 "$zip" | sha256sum -c -
sha256sum -c "$zip.sha256"
work=$(mktemp -d)
python3 - "$zip" "$work" <<'PY'
import hashlib, json, re, sys, zipfile
from pathlib import Path
zip_name, work = sys.argv[1:]
skeleton = {"projects/.gitkeep", "system-projects/.gitkeep", "port/inbox/.gitkeep",
            "port/outbox/.gitkeep", "port/large-files/.gitkeep"}
with zipfile.ZipFile(zip_name) as z:
    members = z.namelist()
    assert len(members) == len(set(members))
    for name in members:
        path = Path(work, name).resolve()
        assert path.is_relative_to(Path(work).resolve()), name
    assert z.testzip() is None
    assert {n for n in members if n.startswith(("projects/","system-projects/","port/"))} == skeleton
    assert all(z.read(x) == b"" for x in skeleton)
    assert ".agents/config/instance.toml" not in members
    m = json.loads(z.read("release-manifest.json"))
    assert m["version"] == "0.6.0-cloud.4"
    assert m["src"] == "60224a0"
    assert ".agents/sa/archive.py" not in members
    for readme in ("README.md","README.en.md"):
        assert b"soyuz-apollo-0.6.0-cloud.4.zip" in z.read(readme)
    assert all(hashlib.sha256(z.read(n)).hexdigest() == sha for n,sha in m["kit"].items())
    z.extractall(work)
print("Manifest, archive and empty project skeleton verified")
PY
cd "$work"
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=Fixture GIT_CONFIG_KEY_1=user.email GIT_CONFIG_VALUE_1=fixture@localhost
python3 -B sa.py init
python3 -B sa.py doctor
for skill in sa-embassy-bridge nevalyashka; do
    python3 -B -m unittest discover -s ".agents/skills/$skill/tests"
    python3 -B .agents/skills/skill-machine/scripts/sm.py check ".agents/skills/$skill" --allow-framework-author --json
done
python3 -B .agents/skills/skill-machine/scripts/sm.py check .agents/skills/skill-machine --self --json
