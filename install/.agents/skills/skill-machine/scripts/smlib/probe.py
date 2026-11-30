"""
---
name: skill-machine-probe
description: Fetch public trust facts for a research link (GitHub, GitLab, Gitee, PyPI or any web page) and append a probe receipt to the run.
type: script
inputs: run slug and http(s) URLs; optional env GITHUB_TOKEN and GITEE_TOKEN (never printed, never stored)
outputs: one ASCII line per URL or a JSON list; exit 0 when every URL got a receipt, SmError (exit 2) on refusal
side_effects: read-only HTTP GET requests (15 s timeout, 1 MB cap); appends probe receipts to runs/<slug>/receipts.jsonl and updates state.json receipts through core
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---
"""
from __future__ import annotations

import codecs
from datetime import date, datetime, timezone
import html
import http.client
import json
import os
import re
import socket
import ssl
import time
from typing import Any, Callable
from urllib.parse import quote, unquote, urlsplit, urlunsplit
import urllib.error
import urllib.request

from . import core

USER_AGENT = "skill-machine-probe/0.4"
TIMEOUT_S = 15
DEADLINE_S = 40  # total time budget for reading one response body
MAX_BODY = 1 << 20  # 1 MB; a fetch returns at most MAX_BODY + 1 bytes, more than MAX_BODY means truncated
TITLE_MAX = 120
LICENSE_MAX = 60
REASON_MAX = 100
FRESH_DAYS = 30
ACTIVE_DAYS = 365
TOKEN_ENVS = ("GITHUB_TOKEN", "GITEE_TOKEN")
API_ACCEPT = "application/json"
PAGE_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"

GITHUB_HOSTS = frozenset({"github.com", "www.github.com"})
GITLAB_HOSTS = frozenset({"gitlab.com", "www.gitlab.com"})
GITEE_HOSTS = frozenset({"gitee.com", "www.gitee.com"})
PYPI_HOSTS = frozenset({"pypi.org", "www.pypi.org", "pypi.python.org"})
GITHUB_RESERVED = frozenset({
    "about", "apps", "collections", "enterprise", "explore", "features", "issues", "login", "marketplace",
    "notifications", "orgs", "pricing", "pulls", "search", "settings", "sponsors", "topics", "trending", "users",
})
GITLAB_RESERVED = frozenset({"api", "dashboard", "explore", "groups", "help", "search", "users"})
GITEE_RESERVED = frozenset({"api", "education", "enterprises", "explore", "features", "gists", "gvp", "help", "login", "organizations", "search", "signup"})
SECRET_QUERY_RE = re.compile(r"(?i)[?&](access_token|private_token|token|api_key|apikey|key|secret|password|passwd)=")
RECEIPT_FIELDS = ("url", "host", "status", "http_status", "stars", "last_activity", "archived", "license", "title", "label", "reason")

Fetch = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


# ---------- network ----------

def _read_capped(resp: Any) -> bytes:
    chunks: list[bytes] = []
    total = 0
    start = time.monotonic()
    while total <= MAX_BODY:
        if time.monotonic() - start > DEADLINE_S:
            raise TimeoutError("read deadline")
        chunk = resp.read(min(1 << 16, MAX_BODY + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def default_fetch(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    """GET with urllib. HTTP errors come back as a status code; network failures raise (probe_url classifies them)."""
    hdrs = dict(headers)
    auth = hdrs.pop("Authorization", None)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    if auth:
        req.add_unredirected_header("Authorization", auth)  # never forwarded to a redirect target
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return int(resp.status), dict(resp.headers.items()), _read_capped(resp)
    except urllib.error.HTTPError as exc:
        return int(exc.code), dict(exc.headers.items()) if exc.headers else {}, b""


def _wire_url(url: str) -> str:
    """URL safe to send: IDN host to punycode, non-ASCII path and query percent-encoded, no userinfo or fragment."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not host.isascii():
        host = host.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    path = quote(parts.path, safe="/%:@!$&'()*+,;=~-._")
    query = quote(parts.query, safe="=&%/:?@!$'()*+,;~-._")
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def _header(headers: dict[str, str], name: str) -> str | None:
    low = name.lower()
    for key, value in headers.items():
        if str(key).lower() == low:
            return str(value)
    return None


def _api_headers() -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Accept": API_ACCEPT}


def _env_token(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


# ---------- small value helpers ----------

def _q(segment: str) -> str:
    return quote(segment, safe="")


def _strip_git(name: str) -> str:
    return name[:-4] if name.lower().endswith(".git") and len(name) > 4 else name


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _ascii_cap(text: str, limit: int) -> str:
    """ascii_safe text cut to limit chars without splitting an escape sequence."""
    out: list[str] = []
    used = 0
    for ch in text:
        piece = core.ascii_safe(ch)
        if used + len(piece) > limit:
            break
        out.append(piece)
        used += len(piece)
    return "".join(out)


def _title(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return _ascii_cap(text, TITLE_MAX) or None


def _license(value: Any) -> str | None:
    """License as info only. GitHub dict (spdx_id), GitLab dict (key), Gitee or PyPI string."""
    if isinstance(value, dict):
        spdx = value.get("spdx_id")
        value = spdx if isinstance(spdx, str) and spdx and spdx != "NOASSERTION" else (value.get("key") or value.get("name"))
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return _ascii_cap(text, LICENSE_MAX) or None


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", raw)
        if not m:
            return None
        try:
            dt = datetime.fromisoformat(m.group(1))
        except ValueError:
            return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso_date(value: Any) -> str | None:
    dt = _parse_ts(value)
    return dt.date().isoformat() if dt else None


def _utc(now: datetime) -> datetime:
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def label_for(last_activity: str | None, now: datetime) -> str:
    """fresh <= 30 days, active <= 365 days, stale older, unknown without a date. Stars and license never count."""
    if not last_activity:
        return "unknown"
    try:
        day = date.fromisoformat(last_activity)
    except ValueError:
        return "unknown"
    days = (_utc(now).date() - day).days
    if days <= FRESH_DAYS:
        return "fresh"
    if days <= ACTIVE_DAYS:
        return "active"
    return "stale"


# ---------- record ----------

def _blank(url: str) -> dict[str, Any]:
    return {
        "url": url, "host": "", "source": None, "status": "error", "http_status": None,
        "stars": None, "last_activity": None, "archived": None, "license": None, "title": None,
        "version": None, "size": None, "sha256": None, "label": "unknown", "reason": None,
    }


def _scrub(text: str) -> str:
    for name in TOKEN_ENVS:
        token = _env_token(name)
        if token and len(token) >= 8:
            text = text.replace(token, "***").replace(_q(token), "***")
    return text


def _finish(rec: dict[str, Any], now: datetime | None) -> dict[str, Any]:
    for key, value in rec.items():
        if isinstance(value, str):
            rec[key] = _scrub(value)
    if rec["reason"] is not None:  # scrub first, then cut: a cut token would slip past the scrub
        rec["reason"] = core.ascii_safe(" ".join(str(rec["reason"]).split()))[:REASON_MAX]
    rec["label"] = label_for(rec["last_activity"], now or datetime.now(timezone.utc)) if rec["status"] == "ok" else "unknown"
    return rec


def _reset_hint(headers: dict[str, str]) -> str:
    raw = _header(headers, "X-RateLimit-Reset") or _header(headers, "RateLimit-Reset")
    if raw and raw.strip().isdigit():
        try:
            stamp = datetime.fromtimestamp(int(raw.strip()), tz=timezone.utc).replace(microsecond=0).isoformat()
            return f", resets {stamp}"
        except (OverflowError, OSError, ValueError):
            pass
    retry = _header(headers, "Retry-After")
    if retry and retry.strip().isdigit():
        return f", retry after {int(retry.strip())}s"
    return ""


def _http_problem(code: int, headers: dict[str, str], api: bool) -> tuple[str, str] | None:
    if 200 <= code < 300:
        return None
    if code in (404, 410):
        return "not-found", f"HTTP {code}"
    if code == 429 or (code == 403 and api):
        return "unavailable", "rate limit" + _reset_hint(headers)
    if code == 403:
        return "unavailable", "HTTP 403: site refuses scripts"
    if code == 401:
        return "unavailable", "HTTP 401: token rejected or login required"
    if code >= 500:
        return "unavailable", f"HTTP {code}: server error"
    return "error", f"HTTP {code}"


def _os_reason(err: BaseException) -> str:
    """Short ASCII cause without the OS message text (Windows localises it)."""
    if isinstance(err, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(err, ssl.SSLError):
        return f"TLS error {getattr(err, 'reason', None) or ''}".strip()
    code = getattr(err, "winerror", None) or getattr(err, "errno", None)
    return f"{type(err).__name__} {code}" if code else type(err).__name__


def _failure(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, TimeoutError):
        return "unavailable", f"timeout ({TIMEOUT_S}s)"
    if isinstance(exc, urllib.error.URLError):
        if isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason):
            return "unavailable", f"timeout ({TIMEOUT_S}s)"
        if isinstance(exc.reason, BaseException):
            return "unavailable", f"network: {_os_reason(exc.reason)}"
        return "unavailable", f"network: {exc.reason}"
    if isinstance(exc, OSError):
        return "unavailable", f"network: {_os_reason(exc)}"
    if isinstance(exc, http.client.HTTPException):
        return "unavailable", f"network: {type(exc).__name__}"
    return "error", f"probe failed: {type(exc).__name__}"


def _get(rec: dict[str, Any], url: str, headers: dict[str, str], fetch: Fetch, api: bool) -> tuple[dict[str, str], bytes] | None:
    """One GET. Sets http_status; on a non-2xx status sets status and reason and returns None."""
    try:
        code, resp_headers, body = fetch(url, headers)
    except urllib.error.HTTPError as exc:
        code, resp_headers, body = exc.code, (dict(exc.headers.items()) if exc.headers else {}), b""
    resp_headers = resp_headers or {}
    rec["http_status"] = int(code)
    problem = _http_problem(int(code), resp_headers, api)
    if problem:
        rec["status"], rec["reason"] = problem
        return None
    return resp_headers, body or b""


def _parse_json(rec: dict[str, Any], body: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        rec["status"], rec["reason"] = "error", "bad JSON from API"
        return None
    if not isinstance(data, dict):
        rec["status"], rec["reason"] = "error", "unexpected API response"
        return None
    return data


def _api_json(rec: dict[str, Any], url: str, headers: dict[str, str], fetch: Fetch) -> dict[str, Any] | None:
    got = _get(rec, url, headers, fetch, api=True)
    if got is None:
        return None
    if len(got[1]) > MAX_BODY:
        rec["status"], rec["reason"] = "error", "API response over 1 MB"
        return None
    data = _parse_json(rec, got[1])
    if data is not None:
        rec["status"] = "ok"
    return data


# ---------- routes ----------

def _route(host: str, segs: list[str]) -> tuple[str, list[str]]:
    """(source, key): source is github, gitlab, gitee, pypi or page."""
    if host in GITHUB_HOSTS and len(segs) >= 2 and segs[0].lower() not in GITHUB_RESERVED:
        return "github", [segs[0], _strip_git(segs[1])]
    if host in GITLAB_HOSTS:
        path = segs[: segs.index("-")] if "-" in segs else segs
        if len(path) >= 2 and path[0].lower() not in GITLAB_RESERVED:
            return "gitlab", path[:-1] + [_strip_git(path[-1])]
    if host in GITEE_HOSTS and len(segs) >= 2 and segs[0].lower() not in GITEE_RESERVED:
        return "gitee", [segs[0], _strip_git(segs[1])]
    if host in PYPI_HOSTS and len(segs) >= 2 and segs[0] in ("project", "pypi"):
        return "pypi", [segs[1]]
    return "page", []


def _probe_github(rec: dict[str, Any], key: list[str], url: str, fetch: Fetch) -> None:
    headers = _api_headers()
    token = _env_token("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = _api_json(rec, f"https://api.github.com/repos/{_q(key[0])}/{_q(key[1])}", headers, fetch)
    if data is None:
        return
    rec["stars"] = _int(data.get("stargazers_count"))
    rec["last_activity"] = _iso_date(data.get("pushed_at"))
    rec["archived"] = _bool(data.get("archived"))
    rec["license"] = _license(data.get("license"))
    rec["title"] = _title(data.get("description"))


def _probe_gitlab(rec: dict[str, Any], key: list[str], url: str, fetch: Fetch) -> None:
    api = f"https://gitlab.com/api/v4/projects/{_q('/'.join(key))}?license=true"
    data = _api_json(rec, api, _api_headers(), fetch)
    if data is None:
        return
    rec["stars"] = _int(data.get("star_count"))
    rec["last_activity"] = _iso_date(data.get("last_activity_at"))
    rec["archived"] = _bool(data.get("archived"))
    rec["license"] = _license(data.get("license"))
    rec["title"] = _title(data.get("description"))


def _probe_gitee(rec: dict[str, Any], key: list[str], url: str, fetch: Fetch) -> None:
    api = f"https://gitee.com/api/v5/repos/{_q(key[0])}/{_q(key[1])}"
    token = _env_token("GITEE_TOKEN")
    if token:
        api += f"?access_token={_q(token)}"
    data = _api_json(rec, api, _api_headers(), fetch)
    if data is None:
        return
    rec["stars"] = _int(data.get("stargazers_count"))
    rec["last_activity"] = _iso_date(data.get("pushed_at"))
    rec["archived"] = _bool(data.get("archived"))
    rec["license"] = _license(data.get("license"))
    rec["title"] = _title(data.get("description"))


def _newest_upload(files: list[Any]) -> str | None:
    newest: datetime | None = None
    for item in files:
        if not isinstance(item, dict):
            continue
        dt = _parse_ts(item.get("upload_time_iso_8601") or item.get("upload_time"))
        if dt and (newest is None or dt > newest):
            newest = dt
    return newest.date().isoformat() if newest else None


def _pypi_partial_info(body: bytes) -> dict[str, Any] | None:
    """The 'info' object from a PyPI index cut at 1 MB (it comes before the long 'releases' map)."""
    text = body[:MAX_BODY].decode("utf-8", errors="replace")
    m = re.search(r'"info"\s*:\s*', text)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, m.end())
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _pypi_version_files(name: str, version: Any, fetch: Fetch) -> list[Any]:
    if not isinstance(version, str) or not version:
        return []
    scratch = _blank("")
    try:
        got = _get(scratch, f"https://pypi.org/pypi/{_q(name)}/{_q(version)}/json", _api_headers(), fetch, api=True)
    except Exception:  # noqa: BLE001 - a second lookup must not spoil the first result
        return []
    if got is None or len(got[1]) > MAX_BODY:
        return []
    data = _parse_json(scratch, got[1])
    urls = data.get("urls") if data else None
    return urls if isinstance(urls, list) else []


def _pypi_license(info: dict[str, Any]) -> str | None:
    value = info.get("license_expression") or info.get("license")
    if not value:
        classifiers = [c for c in info.get("classifiers") or [] if isinstance(c, str) and c.startswith("License ::")]
        value = classifiers[0].split("::")[-1].strip() if classifiers else None
    return _license(value)


def _probe_pypi(rec: dict[str, Any], key: list[str], url: str, fetch: Fetch) -> None:
    name = key[0]
    got = _get(rec, f"https://pypi.org/pypi/{_q(name)}/json", _api_headers(), fetch, api=True)
    if got is None:
        return
    body = got[1]
    files: list[Any] = []
    if len(body) <= MAX_BODY:
        data = _parse_json(rec, body)
        if data is None:
            return
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        files.extend(data.get("urls") or [])
        releases = data.get("releases") if isinstance(data.get("releases"), dict) else {}
        for rel_files in releases.values():
            if isinstance(rel_files, list):
                files.extend(rel_files)
    else:
        info = _pypi_partial_info(body)
        if info is None:
            rec["status"], rec["reason"] = "error", "PyPI index over 1 MB and unreadable"
            return
        files = _pypi_version_files(name, info.get("version"), fetch)
        rec["reason"] = "PyPI index over 1 MB: date of the latest version only"
    rec["status"] = "ok"
    version = info.get("version")
    rec["version"] = _ascii_cap(version, 40) if isinstance(version, str) and version else None
    rec["license"] = _pypi_license(info)
    rec["title"] = _title(info.get("summary"))
    rec["last_activity"] = _newest_upload(files)
    if rec["last_activity"] is None and rec["reason"] is None:
        rec["reason"] = "no release files"


def _charset(headers: dict[str, str], body: bytes) -> str:
    found = None
    m = re.search(r"charset=[\"']?([A-Za-z0-9_.:-]+)", _header(headers, "Content-Type") or "", re.I)
    if m:
        found = m.group(1)
    else:
        mb = re.search(rb"charset=[\"']?([A-Za-z0-9_.:-]+)", body[:4096], re.I)
        if mb:
            found = mb.group(1).decode("ascii", errors="replace")
    if not found:
        return "utf-8"
    if found.lower() in ("gb2312", "gbk", "x-gbk"):
        return "gb18030"
    try:
        return codecs.lookup(found).name
    except LookupError:
        return "utf-8"


def _page_title(headers: dict[str, str], body: bytes) -> str | None:
    text = body.decode(_charset(headers, body), errors="replace")
    m = re.search(r"<title[^>]*>(.*?)</title\s*>", text, re.I | re.S)
    return _title(html.unescape(m.group(1))) if m else None


def _probe_page(rec: dict[str, Any], key: list[str], url: str, fetch: Fetch) -> None:
    got = _get(rec, _wire_url(url), {"User-Agent": USER_AGENT, "Accept": PAGE_ACCEPT}, fetch, api=False)
    if got is None:
        return
    headers, body = got
    truncated = len(body) > MAX_BODY
    body = body[:MAX_BODY]
    rec["status"] = "ok"
    rec["size"] = len(body)
    rec["sha256"] = None if truncated else core.sha256_bytes(body)
    rec["title"] = _page_title(headers, body)
    rec["reason"] = "generic page, cut at 1 MB" if truncated else "generic page"


HANDLERS: dict[str, Callable[[dict[str, Any], list[str], str, Fetch], None]] = {
    "github": _probe_github,
    "gitlab": _probe_gitlab,
    "gitee": _probe_gitee,
    "pypi": _probe_pypi,
    "page": _probe_page,
}


def probe_url(url: str, fetch: Fetch | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Facts for one URL as a probe receipt body. Never raises for network trouble: it reports it."""
    fetch = fetch or default_fetch
    norm = core.norm_url(str(url))
    rec = _blank(norm)
    try:
        parts = urlsplit(norm)
        host = parts.hostname or ""
    except ValueError:
        rec["reason"] = "bad URL"
        return _finish(rec, now)
    if parts.scheme not in ("http", "https"):
        rec["reason"] = "unsupported scheme"
        return _finish(rec, now)
    if not host:
        rec["reason"] = "bad URL: no host"
        return _finish(rec, now)
    rec["host"] = host
    segs = [unquote(s) for s in parts.path.split("/") if s]
    source, key = _route(host, segs)
    rec["source"] = source
    try:
        HANDLERS[source](rec, key, norm, fetch)
    except Exception as exc:  # noqa: BLE001 - every failure becomes an honest receipt
        status, reason = _failure(exc)
        rec = {**_blank(norm), "host": host, "source": source, "http_status": rec["http_status"], "status": status, "reason": reason}
    return _finish(rec, now)


# ---------- command ----------

def _has_secret(norm: str) -> bool:
    """Userinfo (user:pw@host, with or without a scheme) or a token-like query parameter."""
    rest = norm.split("://", 1)[1] if "://" in norm else norm
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    return "@" in authority or bool(SECRET_QUERY_RE.search(norm))


def _check_urls(urls: list[str]) -> list[str]:
    """Validate all URLs before any network call; return them de-duplicated by norm_url, in order.
    Refusals never echo the URL: it may carry a password or a token."""
    if not urls:
        raise core.SmError("no URL given: sm.py probe <slug> <url>...")
    seen: set[str] = set()
    out: list[str] = []
    for i, raw in enumerate(urls, 1):
        norm = core.norm_url(str(raw))
        if _has_secret(norm):
            raise core.SmError(f"URL #{i} carries credentials or a token; nothing was probed. Remove them from the URL here and in research.md, then rerun")
        try:
            parts = urlsplit(norm)
            netloc_ok = bool(parts.hostname)
        except ValueError:
            netloc_ok = False
            parts = None
        if parts is None or parts.scheme not in ("http", "https") or not netloc_ok:
            raise core.SmError(f"URL #{i} is not an http(s) link: pass the full https:// address; nothing was probed")
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def format_line(rec: dict[str, Any]) -> str:
    """One ASCII line per probe result."""
    status = rec.get("status")
    if status != "ok":
        hint = {"unavailable": ", open the page manually", "not-found": ", check the URL"}.get(str(status), "")
        return core.ascii_safe(f"{status}  {rec.get('url')}  {rec.get('reason') or '-'}{hint}")
    shown = re.sub(r"^https?://", "", str(rec.get("url")))
    last = rec.get("last_activity") or "-"
    label = rec.get("label")
    lic = rec.get("license") or "-"
    source = rec.get("source")
    if source == "page":
        line = f'ok  {shown}  http={rec.get("http_status")} size={rec.get("size")} title="{rec.get("title") or "-"}"'
    elif source == "pypi":
        line = f"ok  {shown}  version={rec.get('version') or '-'} last={last} ({label}) license={lic}"
    else:
        stars = rec.get("stars")
        archived = "yes" if rec.get("archived") is True else "no" if rec.get("archived") is False else "-"
        line = f"ok  {shown}  stars={'-' if stars is None else stars} last={last} ({label}) archived={archived} license={lic}"
    return core.ascii_safe(line)


def cmd_probe(slug: str, urls: list[str], as_json: bool = False, fetch: Fetch | None = None, now: datetime | None = None) -> int:
    """Probe each URL and append one probe receipt per URL. 0 when every URL got a receipt; SmError on refusal."""
    run = core.run_dir(slug)
    if not run.is_dir():
        raise core.SmError(f"no run folder runs/{slug}: start it with 'sm.py new {slug}'")
    if core.has_state(slug):
        try:
            consistent = core.receipts_consistent(slug, core.load_state(slug))
        except (ValueError, AttributeError, KeyError, TypeError):  # unparsable or malformed state.json / receipts.jsonl
            raise core.SmError("STATE MISMATCH: state.json or receipts.jsonl does not parse; stop and tell the owner") from None
        if not consistent:
            raise core.SmError("STATE MISMATCH: receipts.jsonl does not match state.json; stop and tell the owner")
    targets = _check_urls(urls)
    results: list[dict[str, Any]] = []
    for url in targets:
        rec = probe_url(url, fetch=fetch, now=now)
        core.append_receipt(slug, "probe", rec)
        results.append(rec)
    if as_json:
        print("[\n" + ",\n".join(json.dumps(r, ensure_ascii=True, sort_keys=True) for r in results) + "\n]")
        return 0
    for rec in results:
        print(format_line(rec))
    counts: dict[str, int] = {}
    for rec in results:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    tally = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    print(core.ascii_safe(f"receipts: {len(results)} probe appended to runs/{slug}/receipts.jsonl ({tally})"))
    return 0
