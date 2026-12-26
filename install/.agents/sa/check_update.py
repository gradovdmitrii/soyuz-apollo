"""
---
name: s-a-check-update
description: Discovers a stable Soyuz-Apollo release on GitHub and GitLab and runs its read-only update plan
type: script
inputs: --target DIR, defaults to the current installation directory
outputs: status of both sources, selected version and SHA-256, updater plan; exit 0 checked, 1 refused or incomplete
side_effects: public HTTPS GET requests and temporary files outside the target
destructive: false
requires_owner: false
version: 0.6.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---
"""

from __future__ import annotations

import argparse
import hashlib
from http.client import HTTPException
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile


GITHUB = "https://api.github.com/repos/gradovdmitrii/soyuz-apollo/releases"
GITLAB = "https://gitlab.com/api/v4/projects/88111466/releases"
DOWNLOADS = {
    "GitHub": "https://github.com/gradovdmitrii/soyuz-apollo/releases/download/{tag}/{asset}",
    "GitLab": "https://gitlab.com/soyuz-apollo-group/Soyuz-Apollo-project/-/releases/{tag}/downloads/{asset}",
}
STABLE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
ZIP_LIMIT = 64 * 1024 * 1024


class Refused(Exception):
    pass


class Unavailable(Exception):
    pass


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise Refused("Release endpoint redirected away from HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read(url: str, limit: int) -> bytes:
    request = Request(url, headers={"User-Agent": "Soyuz-Apollo-Update/1", "Cache-Control": "no-cache"})
    try:
        with build_opener(HTTPSRedirect).open(request, timeout=20) as response:
            data = response.read(limit + 1)
    except HTTPError as error:
        raise Unavailable(f"HTTP {error.code}") from None
    except (OSError, HTTPException) as error:
        raise Unavailable(str(error)) from None
    if len(data) > limit:
        raise Refused("Release response exceeds the download limit")
    return data


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def release_version(item: dict) -> str | None:
    tag = item.get("tag_name")
    if (not isinstance(tag, str) or not tag.startswith("v") or not STABLE.fullmatch(tag[1:])
            or item.get("draft") or item.get("prerelease") or item.get("upcoming_release")):
        return None
    return tag[1:]


def resolve_releases(host: str, version: str | None = None) -> str:
    if host == "GitHub":
        url = GITHUB + (f"/tags/v{version}" if version else "/latest")
    else:
        url = GITLAB + (f"/v{version}" if version else "?per_page=30&order_by=released_at&sort=desc")
    try:
        records = json.loads(read(url, 4 * 1024 * 1024))
        records = records if isinstance(records, list) else [records]
        versions = [candidate for item in records if (candidate := release_version(item))]
    except (AttributeError, TypeError, ValueError) as error:
        raise Refused(f"{host} release API returned invalid metadata") from error
    if not versions:
        raise Unavailable("no stable release")
    if version and versions != [version]:
        raise Refused(f"{host} returned the wrong release tag for v{version}")
    return max(versions, key=version_key)


def download(host: str, version: str) -> tuple[bytes, str]:
    name = f"soyuz-apollo-{version}.zip"
    url = DOWNLOADS[host].format(tag=f"v{version}", asset=name)
    try:
        checksum = read(url + ".sha256", 4096).decode("utf-8-sig").split()
    except UnicodeError as error:
        raise Refused(f"{host} returned an invalid checksum file for v{version}") from error
    if (len(checksum) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum[0])
            or checksum[1].removeprefix("*") != name):
        raise Refused(f"{host} returned an invalid checksum file for v{version}")
    archive = read(url, ZIP_LIMIT)
    digest = hashlib.sha256(archive).hexdigest()
    if digest != checksum[0].lower():
        raise Refused(f"{host} ZIP does not match its SHA-256 for v{version}")
    return archive, digest


def report(message: str) -> None:
    print(message, flush=True)


def check_sources(installed: str) -> tuple[str, bytes, str] | None:
    latest: dict[str, str] = {}
    for host in DOWNLOADS:
        try:
            latest[host] = resolve_releases(host)
            report(f"SOURCE {host} latest stable v{latest[host]}")
        except Unavailable as error:
            report(f"SOURCE {host} unavailable: {error}")
    if not latest:
        raise Refused("No official source returned a stable release")
    candidate = max(latest.values(), key=version_key)
    if STABLE.fullmatch(installed) and version_key(candidate) <= version_key(installed):
        if len(latest) != len(DOWNLOADS):
            raise Refused(f"No newer release found for {installed}; only one source answered")
        report(f"NO-NEWER-RELEASE installed {installed}; latest published stable {candidate}")
        return None

    packages: dict[str, tuple[bytes, str]] = {}
    for host, version in latest.items():
        try:
            if version != candidate:
                report(f"SOURCE {host} latest is older; checking exact tag v{candidate}")
                resolve_releases(host, candidate)
            archive, digest = download(host, candidate)
            packages[host] = archive, digest
            report(f"ZIP {host} v{candidate} SHA-256 {digest}")
        except Unavailable as error:
            report(f"ZIP {host} v{candidate} unavailable: {error}")
    if not packages:
        raise Refused(f"No official source could supply v{candidate}")
    archive, digest = next(iter(packages.values()))
    if any(other != digest for _, other in packages.values()):
        raise Refused(f"Official sources disagree on the ZIP for v{candidate}")
    verification = "MATCH" if len(packages) == len(DOWNLOADS) else "SINGLE-SOURCE"
    report(f"{verification} v{candidate} SHA-256 {digest} ({', '.join(packages)})")
    return candidate, archive, digest


def unpack(archive: Path, into: Path, version: str) -> None:
    with ZipFile(archive) as bundle:
        names = set()
        total = 0
        for member in bundle.infolist():
            name = member.filename.removesuffix("/")
            parts = name.split("/")
            file_type = stat.S_IFMT(member.external_attr >> 16)
            if (name.casefold() in names or file_type not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or any(not part or part in (".", "..") or part.endswith((".", " "))
                           or part.casefold() == ".git" or PureWindowsPath(part).is_reserved()
                           or re.search(r'[\\:*?"<>|\x00-\x1f]', part) for part in parts)):
                raise Refused(f"Unsafe archive path: {member.filename!r}")
            names.add(name.casefold())
            total += member.file_size
        if total > 4 * ZIP_LIMIT:
            raise Refused("Extracted package exceeds the size limit")
        manifest = json.loads(bundle.read("release-manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("version") != version:
            raise Refused("Release tag and ZIP manifest name different versions")
        bundle.extractall(into)


def plan(target: Path, version: str, data: bytes, digest: str) -> int:
    temp = Path(tempfile.gettempdir()).resolve()
    if temp.is_relative_to(target):
        raise Refused("System temporary directory is inside the installation")
    with tempfile.TemporaryDirectory(prefix="sa-check-update-", dir=temp) as scratch:
        work = Path(scratch)
        archive = work / f"soyuz-apollo-{version}.zip"
        archive.write_bytes(data)
        archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        package = work / "package"
        unpack(archive, package, version)
        updater = [sys.executable, "-I", "-B", str(package / "update.py")]
        subprocess.run([*updater, "verify", "--zip", str(archive)], cwd=package, check=True, timeout=120)
        return subprocess.run([*updater, "plan", "--target", str(target)], cwd=package, timeout=120).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare official Soyuz-Apollo releases and show a read-only plan.")
    parser.add_argument("--target", type=Path, default=Path.cwd(), help="installed Soyuz-Apollo root")
    target = parser.parse_args(argv).target.resolve()
    try:
        version_file = target / ".agents" / "VERSION"
        if not version_file.is_file() or not (target / "AGENTS.md").is_file():
            raise Refused(f"{target} is not a Soyuz-Apollo installation")
        installed = version_file.read_text(encoding="utf-8-sig").strip().split(" (src", 1)[0]
        report(f"INSTALLED {installed} at {target}")
        checked = check_sources(installed)
        return plan(target, *checked) if checked else 0
    except (Refused, OSError, ValueError, KeyError, BadZipFile, subprocess.SubprocessError) as error:
        print(f"REFUSED {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
