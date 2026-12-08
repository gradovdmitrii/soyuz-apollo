#!/bin/sh
set -eu
cd "$CI_PROJECT_DIR/publish"
zip=soyuz-apollo-0.6.0-cloud.2.zip
printf '%s  %s\n' e46c08188e9c539df9467b35a1a97b48a62a4c5b26d9d0f686be042787bf4a06 "$zip" | sha256sum -c -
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
    assert m["version"] == "0.6.0-cloud.2"
    assert m["src"] == "97f0bd2"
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
