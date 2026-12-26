"""
---
name: cloud-bridge-sa-cloud-clone
description: Inspect, inventory, compare, save and receive portable Station modules.
type: script
inputs: command, Station, module scope, direction, role, paths and expected digest
outputs: JSON status or version
side_effects: explicit operations create inventory, parcel, registry, staging tree or receipts
destructive: false
requires_owner: true
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (SA-Cloud-Clone packaging) | 2026-12
---
SA-Cloud-Clone: create read-only inventories and checked, external parcels.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import uuid
from zipfile import BadZipFile, ZipFile

sys.dont_write_bytecode = True
import parcel_engine as pe
import family_registry as fr
from station_contract import destination_name, environment_name, named_source, reception_role, station_version

VERSION = "0.1.3-bridge.1"
INV = "sa-cloud-clone-inventory/1"
SPHERE = re.compile(r"(projects|system-projects)/[a-z0-9][a-z0-9-]{0,62}")

def outcomes(**v):
    print(json.dumps(v, ensure_ascii=True, sort_keys=True))

def hexdigest(x):
    return hashlib.sha256(pe.as_bytes(x)).hexdigest()

def select(root, modules):
    if not modules or len(set(modules)) != len(modules):
        raise pe.Refusal("missing_or_duplicate_module")
    if "station" in modules:
        if len(modules) != 1:
            raise pe.Refusal("station_cannot_combine_with_other_modules")
        return (".",), []
    paths, missing = [], []
    for module in modules:
        if module == "core":
            paths += [p for p in pe.CORE_PATHS if (root / p).exists() or (root / p).is_symlink()]
            continue
        if not SPHERE.fullmatch(module):
            raise pe.Refusal("unknown_module")
        folder = pe.guarded(root / module)
        if not folder.is_dir() or pe.entry_type(pe.guarded(folder / "AGENTS.md")) != "file":
            raise pe.Refusal("sphere_missing_or_invalid")
        paths.append(module)
        chron = "system-projects/nevalyashka/memory/" + module
        matches = [path for path in (chron, module + "/chronicle")
                   if (root / path).exists() or (root / path).is_symlink()]
        if not matches:
            missing.append(module)
        for link in matches:
            pe.guarded(root / link)
            if link == chron:
                paths.append(link)
    # A selected Nevalyashka Sphere may already contain another Sphere's chronicle.
    selected = []
    for path in sorted(set(paths)):
        if not any(path.startswith(parent + "/") for parent in selected):
            selected.append(path)
    return pe.choose(root, selected), missing

def source(root, modules, direction, transport_registry=False):
    stamp = station_version(root)
    scope, missing = select(root, modules)
    if transport_registry and scope != (".",):
        if not any(fr.REG.startswith(p+"/") for p in scope):
            scope = pe.choose(root, [*scope,fr.REG])
    m = pe.plan(root, scope, direction)
    m.update(modules=sorted(modules), station_version=stamp, chronicle_not_found=sorted(missing))
    return m

def external(root, path):
    path = pe.guarded(path)
    if path == root or root in path.parents:
        raise pe.Refusal("output_must_be_outside_source_station")
    if any((p / ".agents/VERSION").is_file() and (p / "sa.py").is_file() for p in path.parents):
        raise pe.Refusal("output_must_be_outside_live_station")
    return path

def write_new(path, obj):
    with path.open("xb") as f:
        f.write(pe.as_bytes(obj) + b"\n")

def origin_name(root, supplied=None):
    record = root.parent/"environment.json"
    if root.name.startswith("S-A-C-"):
        if record.is_file():
            with pe.guarded(record).open("rb") as stream:
                raw = stream.read(8193)
            if len(raw) > 8192:
                raise pe.Refusal("environment_receipt_too_large")
            rec = json.loads(raw)
            origin = rec["source_station"]
            if rec["name"] != root.name or origin != environment_name("new",origin):
                raise pe.Refusal("environment_receipt_mismatch")
            if supplied is not None and environment_name("new",supplied) != origin:
                raise pe.Refusal("station_name_conflict")
            return origin
        if supplied is None:
            raise pe.Refusal("owner_station_name_required_for_unregistered_clone")
        origin = environment_name("new",supplied)
        legacy = environment_name("clone", supplied)
        if root.name != legacy:
            reception_role(origin,root.name)
        return origin
    return named_source(root,supplied)


def stable_inventory(root, modules, station_id, check_id):
    start = datetime.now(timezone.utc)
    one = source(root, modules, "local-to-local")
    again = source(root, modules, "local-to-local")
    if one != again:
        raise pe.Refusal("source_changed")
    return dict(format=INV, station_id=station_id, check_id=check_id, started_at=start.isoformat(),
                checked_at=datetime.now(timezone.utc).isoformat(), modules=again["modules"],
                entries=again["entries"], digest=hexdigest(again["entries"]))

def valid_time(rec, now):
    start = datetime.fromisoformat(rec["started_at"])
    end = datetime.fromisoformat(rec["checked_at"])
    return now-timedelta(minutes=20) <= start <= end <= now+timedelta(seconds=30)

def compare(left, right, check_id):
    now = datetime.now(timezone.utc)
    if not check_id or any(x["format"] != INV or x["check_id"] != check_id or not valid_time(x, now)
                           for x in (left,right)):
        raise pe.Refusal("same_fresh_check_required")
    if left["modules"] != right["modules"] or left["station_id"] == right["station_id"]:
        raise pe.Refusal("scope_or_station_mismatch")
    for x in (left, right):
        if len(x["entries"]) > pe.MAX_ROWS or hexdigest(x["entries"]) != x["digest"]:
            raise pe.Refusal("inventory_invalid")
    a,b = ({row["path"]:row for row in x["entries"]} for x in (left,right))
    for raw, x in ((a,left),(b,right)):
        if len(raw) != len(x["entries"]):
            raise pe.Refusal("inventory_invalid")
        for path in raw:
            pe.portable(path)
    both = a.keys() & b.keys()
    diff = dict(only_left=sorted(a.keys()-b.keys()), only_right=sorted(b.keys()-a.keys()),
                different=sorted(p for p in both if a[p]!=b[p]))
    return dict(status="different" if any(diff.values()) else "match", equal=len(both)-len(diff["different"]),
                check_id=check_id, **diff)

def main():
    parser = argparse.ArgumentParser(description="SA-Cloud-Clone: inspect, save and receive; never apply to live Station.")
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("inspect", "inventory", "save"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--station", required=True, type=Path)
        if name != "inspect":
            cmd.add_argument("--module", action="append", required=True)
            cmd.add_argument("--out", required=True, type=Path)
        if name == "inventory":
            cmd.add_argument("--station-id", required=True)
            cmd.add_argument("--check-id", required=True)
        if name == "save":
            cmd.add_argument("--station-name", help="owner-supplied original Station name, only needed for a legacy folder")
            cmd.add_argument("--direction", required=True, choices=pe.DIRECTIONS)
            cmd.add_argument("--target-role", required=True, choices=("original","clone"))
            cmd.add_argument("--clone-number", type=int, help="already approved clone number; this command does not allocate")
    cmd = commands.add_parser("receive")
    cmd.add_argument("--bundle", type=Path, required=True)
    cmd.add_argument("--sha256", required=True)
    cmd.add_argument("--staging", type=Path, required=True)
    cmd.add_argument("--direction", choices=pe.DIRECTIONS, required=True)
    cmd.add_argument("--module", action="append", required=True)
    cmd.add_argument("--expect-target-root", required=True, help="exact target root from the approved sender receipt")
    cmd.add_argument("--expect-station-name", help="optional check against the sender receipt; never renames clone")
    cmd = commands.add_parser("name")
    cmd.add_argument("--kind", choices=("new","clone"), required=True)
    cmd.add_argument("--clone-number", type=int)
    cmd.add_argument("--name", required=True)
    cmd = commands.add_parser("compare")
    cmd.add_argument("--left", type=Path, required=True)
    cmd.add_argument("--right", type=Path, required=True)
    cmd.add_argument("--check-id", required=True)
    for subname in ("registry-init", "registry-reserve"):
        cmd = commands.add_parser(subname)
        cmd.add_argument("--station", required=True, type=Path)
        if subname=="registry-init":
            cmd.add_argument("--station-name")
        else:
            cmd.add_argument("--expected-revision", required=True, type=int)
    cmd = commands.add_parser("registry-compare")
    cmd.add_argument("--left", required=True, type=Path)
    cmd.add_argument("--right", required=True, type=Path)
    a = parser.parse_args()
    try:
        if a.cmd=="registry-init":
            reg=fr.init(pe.guarded(a.station),a.station_name)
            outcomes(status="registry_created",family_id=reg["family_id"],revision=0)
            return 0
        if a.cmd=="registry-reserve":
            reg,row=fr.reserve(pe.guarded(a.station),a.expected_revision)
            outcomes(status="clone_number_reserved",revision=reg["revision"],**row)
            return 0
        if a.cmd=="registry-compare":
            outcomes(**fr.compare(a.left,a.right))
            return 0
        if a.cmd == "name":
            outcomes(status="name_validated", name=destination_name(a.name,"original" if a.kind=="new" else "clone",a.clone_number))
            return 0
        if a.cmd == "compare":
            def read(f):
                with pe.guarded(f).open("rb") as stream:
                    blob = stream.read(32*1024**2+1)
                if len(blob)>32*1024**2:
                    raise pe.Refusal("inventory_too_large")
                return json.loads(blob)
            outcomes(**compare(read(a.left),read(a.right),a.check_id))
            return 0
        if a.cmd == "receive":
            bundle = pe.guarded(a.bundle)
            if pe.entry_type(bundle) != "file":
                raise pe.Refusal("parcel_requires_regular_file")
            with bundle.open("rb") as stream:
                if not re.fullmatch("[0-9a-f]{64}", a.sha256) or pe.digest(stream, limit=pe.LIMIT+100*1024**2)[1] != a.sha256:
                    raise pe.Refusal("bundle_digest_mismatch")
                stream.seek(0)
                with ZipFile(stream) as z:
                    m, _ = pe.read_manifest(z)
                    if m.get("format") != pe.FORMAT:
                        raise pe.Refusal("incompatible_parcel_format")
                    member=m["target_root"]+"/"+fr.REG
                    if member not in z.namelist() or z.getinfo(member).file_size>fr.LIMIT:
                        raise pe.Refusal("family_registry_required")
                    regbytes=z.read(member)
                    registry=fr.validate(json.loads(regbytes))
                    if (hashlib.sha256(regbytes).hexdigest()!=m["registry_sha256"]
                        or registry["family_id"]!=m["family_id"]
                        or registry["revision"]!=m["registry_revision"]
                        or registry["original"]!=m["source_station"]):
                        raise pe.Refusal("parcel_registry_mismatch")
                    if not re.fullmatch(r"[a-f0-9]{32}", m["parcel_id"]):
                        raise pe.Refusal("invalid_parcel_id")
                    if pe.portable(m["archive_name"]) != m["archive_name"].casefold() or "/" in m["archive_name"] or not m["archive_name"].lower().endswith(".zip"):
                        raise pe.Refusal("invalid_archive_name")
            origin = m["source_station"]
            if origin != environment_name("new", origin):
                raise pe.Refusal("invalid_source_station_name")
            if a.expect_station_name is not None and environment_name("new",a.expect_station_name) != origin:
                raise pe.Refusal("source_station_mismatch")
            label = m["target_root"]
            kind, number = reception_role(origin,label)
            if number is not None and number > registry["revision"]:
                raise pe.Refusal("clone_number_not_reserved")
            if label != a.expect_target_root or kind != m["target_role"] or number != m["clone_number"]:
                raise pe.Refusal("target_root_mismatch")
            stage = pe.guarded(a.staging)
            if stage.name != "staging" or not stage.is_dir() or any(
                (p/".agents/VERSION").is_file() and (p/"sa.py").is_file() for p in (stage,*stage.parents)
            ):
                raise pe.Refusal("restore_requires_external_staging")
            if len(set(a.module)) != len(a.module) or any(
                x not in ("station","core") and not SPHERE.fullmatch(x) for x in a.module
            ) or ("station" in a.module and a.module != ["station"]):
                raise pe.Refusal("unknown_module")
            key = pe.portable(label)
            lockpath = stage / (".name-" + hexdigest(key) + ".lock")
            with lockpath.open("xb"):
                pass
            try:
                for item in stage.iterdir():
                    if item.name.startswith("snapshot-") and pe.entry_type(item) == "dir":
                        record = item / "environment.json"
                        if record.is_file() and pe.portable(json.loads(pe.guarded(record).read_text(encoding="utf-8"))["name"]) == key:
                            raise pe.Refusal("environment_name_conflict")
                if any(pe.portable(x.name) == key for x in stage.iterdir()):
                    raise pe.Refusal("environment_name_conflict")
                if not str(stage).isascii() or any(ch.isspace() for ch in str(stage)):
                    raise pe.Refusal("technical_staging_path_must_be_ascii_without_spaces")
                ready,n = pe.restore(bundle,stage,a.sha256,a.direction,label,a.module,origin)
                record = ready.parent / "environment.json"
                try:
                    act = ready.parent / Path(m["archive_name"]).with_suffix(".receipt.json")
                    write_new(act,dict(schema="sa-port-receipt/1", status="parcel_intact",
                               archive=m["archive_name"], parcel_id=m["parcel_id"], sha256=a.sha256,
                               target_root=label,family_id=registry["family_id"],registry_revision=registry["revision"],
                               direction=a.direction, runtime_check="not_run", live_station_updated=False))
                    write_new(record, {"name":label,"source_station":origin,"kind":kind,"clone_number":number,"runtime_directory":ready.name,
                                       "sha256":a.sha256,"modules":sorted(a.module),"runtime_check":"not_run"})
                except OSError:
                    outcomes(status="parcel_intact_environment_receipt_incomplete", destination=str(ready),
                             name=label, sha256=a.sha256, live_station_updated=False)
                    return 1
            finally:
                lockpath.unlink(missing_ok=True)
            outcomes(status="parcel_intact", destination=str(ready), name=label, source_station=origin, entries=n,
                     sha256=a.sha256, runtime_check="not_run", live_station_updated=False, environment_receipt=str(record), acceptance_act=str(act), family_id=registry["family_id"], registry_revision=registry["revision"])
            return 0
        root = pe.guarded(a.station)
        if a.cmd == "inspect":
            stamp = station_version(root)
            items = sorted(p.relative_to(root).as_posix() for contour in ("projects","system-projects")
                           if (root/contour).is_dir() and not (root/contour).is_symlink()
                           for p in (root/contour).iterdir() if SPHERE.fullmatch(p.relative_to(root).as_posix())
                           and not p.is_symlink() and (p/"AGENTS.md").is_file())
            outcomes(status="station_recognized", station_version=stamp, root=str(root),
                     modules=["station","core",*items])
            return 0
        out = external(root,a.out)
        if a.cmd == "inventory":
            inv=stable_inventory(root,a.module,a.station_id,a.check_id)
            write_new(out,inv)
            outcomes(status="inventory_created", path=str(out), entries=len(inv["entries"]), digest=inv["digest"])
        else:
            if out.suffix.lower()!=".zip":
                raise pe.Refusal("parcel_requires_zip_filename")
            receipt = external(root,out.with_suffix(".receipt.json"))
            if receipt.exists():
                raise pe.Refusal("receipt_already_exists")
            raw,registry=fr.load(root)
            m = source(root,a.module,a.direction,transport_registry=True)
            m["source_station"] = origin_name(root,a.station_name if a.station_name is not None else registry["original"])
            if registry["original"]!=m["source_station"]:
                raise pe.Refusal("source_station_registry_mismatch")
            regsha=hashlib.sha256(raw).hexdigest()
            if not any(x["path"]==fr.REG and x.get("sha256")==regsha for x in m["entries"]):
                raise pe.Refusal("registry_revision_changed")
            m.update(parcel_id=uuid.uuid4().hex,archive_name=out.name,family_id=registry["family_id"],
                     registry_revision=registry["revision"],registry_sha256=regsha)
            m["target_role"], m["clone_number"] = a.target_role,a.clone_number
            m["target_root"] = destination_name(m["source_station"],a.target_role,a.clone_number)
            if a.clone_number is not None and a.clone_number>registry["revision"]:
                raise pe.Refusal("clone_number_not_reserved")
            sha=pe.pack(root,m,out)
            result=dict(schema="sa-port-receipt/1", status="parcel_saved", parcel_id=m["parcel_id"], archive=out.name, family_id=registry["family_id"], registry_revision=registry["revision"],
                        sha256=sha, inventory_sha256=hexdigest(m), modules=m["modules"], scope=m["scope"],
                        station_version=m["station_version"], source_station=m["source_station"], target_root=m["target_root"], target_role=m["target_role"], clone_number=m["clone_number"], entries=len(m["entries"]), direction=a.direction,
                        chronicle_not_found=m["chronicle_not_found"], runtime_check="not_run")
            try:
                write_new(receipt,result)
            except OSError:
                outcomes(**{**result,"status":"parcel_saved_receipt_incomplete"})
                return 1
            outcomes(**result,path=str(out),receipt=str(receipt))
        return 0
    except (pe.Refusal, ValueError) as err:
        msg=str(err)
        outcomes(status=msg if re.fullmatch(r"[a-z0-9_]+",msg) else "invalid_input")
    except FileExistsError:
        outcomes(status="destination_already_exists")
    except (OSError, KeyError, TypeError, AttributeError, BadZipFile) as err:
        outcomes(status="invalid_input_or_io",kind=type(err).__name__)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
