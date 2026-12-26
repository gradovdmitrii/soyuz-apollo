"""
---
name: cloud-bridge-family-registry
description: Validate the public family registry and manage single-issuer reservations.
type: script
inputs: Station, requested name or expected revision
outputs: registry and allocation status
side_effects: explicit initialization or reservation writes local registry data
destructive: false
requires_owner: true
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (SA-Cloud-Clone packaging) | 2026-12
---
Experimental, single-issuer local registry; does not implement leader promotion.
"""
from __future__ import annotations
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import uuid
import parcel_engine as pe
from station_contract import destination_name, environment_name, named_source, station_version

REG = ".sa-clone/registry.json"
WRITER = ".sa-clone/issuer.local"
SCHEMA = "sa-clone-registry/1"
LIMIT = 2 * 1024**2

def refuse(status):
    raise pe.Refusal(status)

def path_json(p):
    p = pe.guarded(p)
    if pe.entry_type(p) != "file":
        refuse("not_a_regular_registry_file")
    with p.open("rb") as f:
        b = f.read(LIMIT+1)
    if len(b)>LIMIT:
        refuse("registry_too_large")
    return b, json.loads(b)

def validate(b):
    if (set(b) != {"schema","family_id","original","issuer_sha256","revision","reservations"}
        or b["schema"]!=SCHEMA or not re.fullmatch(r"[a-f0-9]{32}",b["family_id"])
        or not re.fullmatch(r"[a-f0-9]{64}",b["issuer_sha256"])
        or b["original"]!=environment_name("new",b["original"])
        or not isinstance(b["reservations"],list)
        or type(b["revision"]) is not int or b["revision"]!=len(b["reservations"])):
        refuse("invalid_registry")
    for number,row in enumerate(b["reservations"],1):
        if row != {"number":number,"target_root":destination_name(b["original"],"clone",number)}:
            refuse("invalid_registry_reservation")
    return b

def load(root):
    try:
        raw,value=path_json(root/REG)
    except FileNotFoundError:
        refuse("family_registry_required")
    return raw,validate(value)

def init(root, supplied):
    station_version(root)
    if root.name.startswith("S-A-C-"):
        refuse("clones_cannot_initialize_authority")
    original=named_source(root,supplied)
    folder=pe.guarded((root/REG).parent)
    folder.mkdir(exist_ok=True)
    target=pe.guarded(root/REG)
    writer=pe.guarded(root/WRITER)
    if target.exists() or writer.exists():
        refuse("family_registry_exists")
    private=secrets.token_bytes(32)
    value=dict(schema=SCHEMA, family_id=uuid.uuid4().hex, original=original,
               issuer_sha256=sha256(private).hexdigest(), revision=0, reservations=[])
    fd=os.open(writer,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(private)
        with target.open("xb") as f:
            f.write(pe.as_bytes(value)+b"\n")
    except OSError:
        writer.unlink(missing_ok=True)
        raise
    return value

def reserve(root, expected):
    station_version(root)
    if root.name.startswith("S-A-C-"):
        refuse("clones_cannot_allocate_numbers")
    p=pe.guarded(root/REG)
    lock=p.parent/"write.lock"
    with lock.open("xb"):
        pass
    tmp=None
    try:
        raw,obj=load(root)
        try:
            writer=pe.guarded(root/WRITER)
            if pe.entry_type(writer)!="file":
                refuse("local_issuer_required")
            with writer.open("rb") as f:
                private=f.read(33)
        except FileNotFoundError:
            refuse("local_issuer_required")
        if len(private)!=32 or sha256(private).hexdigest()!=obj["issuer_sha256"]:
            refuse("local_issuer_required")
        if obj["revision"]!=expected:
            refuse("registry_revision_changed")
        number=expected+1
        row=dict(number=number,target_root=destination_name(obj["original"],"clone",number))
        obj["revision"]=number
        obj["reservations"].append(row)
        with tempfile.NamedTemporaryFile(prefix=".registry-write-",dir=p.parent,delete=False) as f:
            tmp=Path(f.name)
            f.write(pe.as_bytes(obj)+b"\n")
            f.flush()
            os.fsync(f.fileno())
        if p.read_bytes()!=raw:
            refuse("registry_revision_changed")
        os.replace(tmp,p)
        tmp=None
        return obj,row
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)

def compare(left,right):
    a=validate(path_json(left)[1]); b=validate(path_json(right)[1])
    if a["family_id"]!=b["family_id"] or a["original"]!=b["original"]:
        return {"status":"different_families"}
    low,high=sorted((a,b),key=lambda x:x["revision"])
    if (a["issuer_sha256"]!=b["issuer_sha256"]
        or high["reservations"][:low["revision"]]!=low["reservations"]):
        return {"status":"registry_diverged"}
    state="registry_match" if a==b else ("right_newer" if high is b else "left_newer")
    return dict(status=state, left_revision=a["revision"],right_revision=b["revision"],
                family_id=a["family_id"],missing_numbers=[r["number"] for r in high["reservations"][low["revision"]:]],
                applied=False)
