"""Session directory: host publishes tunnel URL; viewer looks it up by session ID.

Uses ntfy.sh as a public message bus. Topic is derived from the session ID so
the viewer never types a relay URL. Empty/stale/placeholder payloads are
rejected instead of being turned into a wss hostname that 11001's.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from . import DIRECTORY_SALT, NTFY_ORIGIN
from .errors import InvalidPublicHost, SessionNotPublished
from .netguard import canonical_wss, parse_public_wss

USER_AGENT = "QuickConnect/1.0"
PUBLISH_TTL_HINT_SEC = 60 * 30
MAX_ANNOUNCEMENT_AGE_SEC = 60 * 15
HTTP_TIMEOUT = 12.0


@dataclass(frozen=True)
class Announcement:
    session_id: str
    wss: str
    published_at: float
    hostname: str
    port: int
    path: str
    raw: dict[str, Any]

    @property
    def age_sec(self) -> float:
        return max(0.0, time.time() - self.published_at)


def ntfy_topic(session_id: str) -> str:
    sid = str(session_id).strip()
    if not sid:
        raise SessionNotPublished("Session ID is required.")
    digest = hashlib.sha256(f"{DIRECTORY_SALT}:{sid}".encode("utf-8")).hexdigest()
    # ntfy topics: alphanumeric, dash, underscore; max 64.
    return f"qc{digest[:32]}"


def ntfy_url(session_id: str, origin: str = NTFY_ORIGIN) -> str:
    return f"{origin.rstrip('/')}/{ntfy_topic(session_id)}"


def _http_json_lines(url: str, timeout: float = HTTP_TIMEOUT) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise SessionNotPublished(f"Directory lookup failed ({exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise SessionNotPublished(f"Cannot reach the session directory: {exc.reason}") from exc
    if not body:
        return []
    rows: list[dict[str, Any]] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def parse_announcement(payload: Any, expected_session_id: str | None = None) -> Announcement:
    if isinstance(payload, str):
        text = payload.strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise InvalidPublicHost("Directory payload is not JSON.") from exc
    elif isinstance(payload, dict):
        data = payload
    else:
        raise InvalidPublicHost("Directory payload is empty.")

    if data.get("app") not in {None, "quick-connect", "Quick Connect"}:
        # Ignore unrelated ntfy traffic on a colliding topic.
        if data.get("v") not in {1, "1"}:
            raise InvalidPublicHost("Directory payload is not a Quick Connect announcement.")

    session_id = str(data.get("session_id") or data.get("session") or "").strip()
    if expected_session_id and session_id != str(expected_session_id).strip():
        raise InvalidPublicHost("Directory payload session ID does not match.")
    if not session_id:
        raise InvalidPublicHost("Directory payload is missing a session ID.")

    wss_raw = data.get("wss") or data.get("url") or data.get("tunnel") or ""
    wss = canonical_wss(str(wss_raw))
    host, port, path = parse_public_wss(wss)

    published_at = data.get("published_at") or data.get("time") or 0
    try:
        published_at_f = float(published_at)
    except (TypeError, ValueError):
        published_at_f = 0.0
    if published_at_f > 1e12:
        published_at_f /= 1000.0

    return Announcement(
        session_id=session_id,
        wss=wss,
        published_at=published_at_f,
        hostname=host,
        port=port,
        path=path,
        raw=data,
    )


def build_announcement(session_id: str, wss: str) -> dict[str, Any]:
    canonical = canonical_wss(wss)
    host, port, path = parse_public_wss(canonical)
    now = time.time()
    return {
        "v": 1,
        "app": "quick-connect",
        "session_id": str(session_id).strip(),
        "wss": canonical,
        "https": f"https://{host}{path if path != '/' else ''}",
        "hostname": host,
        "port": port,
        "published_at": now,
        "expires_at": now + PUBLISH_TTL_HINT_SEC,
    }


def publish(session_id: str, wss: str, *, origin: str = NTFY_ORIGIN) -> Announcement:
    payload = build_announcement(session_id, wss)
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        ntfy_url(session_id, origin),
        data=body,
        method="POST",
        headers={
            "Title": f"Quick Connect {session_id}",
            "Tags": "computer",
            # text/plain: ntfy treats application/json as its publish API
            # (expects {"topic","message"}), which would drop our payload.
            "Content-Type": "text/plain; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            resp.read()
    except urllib.error.URLError as exc:
        raise SessionNotPublished(f"Could not publish session address: {exc.reason}") from exc
    return parse_announcement(payload, expected_session_id=session_id)


def lookup(
    session_id: str,
    *,
    origin: str = NTFY_ORIGIN,
    max_age_sec: float = MAX_ANNOUNCEMENT_AGE_SEC,
) -> Announcement:
    """Return the newest valid public announcement for this session ID."""
    sid = str(session_id).strip()
    if not sid:
        raise SessionNotPublished("Enter a session ID.")
    url = ntfy_url(sid, origin) + "/json?poll=1&since=all"
    rows = _http_json_lines(url)
    announcements: list[Announcement] = []
    for row in rows:
        if row.get("event") not in {None, "message"}:
            continue
        message = row.get("message")
        if message is None:
            continue
        try:
            ann = parse_announcement(message, expected_session_id=sid)
        except (InvalidPublicHost, SessionNotPublished):
            continue
        event_time = row.get("time")
        if event_time and ann.published_at <= 0:
            try:
                published = float(event_time)
                if published > 1e12:
                    published /= 1000.0
                ann = Announcement(
                    session_id=ann.session_id,
                    wss=ann.wss,
                    published_at=published,
                    hostname=ann.hostname,
                    port=ann.port,
                    path=ann.path,
                    raw=ann.raw,
                )
            except (TypeError, ValueError):
                pass
        if max_age_sec and ann.published_at and ann.age_sec > max_age_sec:
            continue
        announcements.append(ann)
    if not announcements:
        raise SessionNotPublished(
            "No live internet address for this session. On the host computer, "
            "click Share and wait until the session shows Ready — then join "
            "with the session ID and password only."
        )
    announcements.sort(key=lambda a: a.published_at)
    return announcements[-1]


def lookup_until_ready(
    session_id: str,
    *,
    origin: str = NTFY_ORIGIN,
    attempts: int = 30,
    delay: float = 0.5,
) -> Announcement:
    last_err: Exception | None = None
    for _ in range(attempts):
        try:
            return lookup(session_id, origin=origin)
        except SessionNotPublished as exc:
            last_err = exc
            time.sleep(delay)
    assert last_err is not None
    raise last_err


def publish_until_visible(
    session_id: str,
    wss: str,
    *,
    origin: str = NTFY_ORIGIN,
    attempts: int = 20,
) -> Announcement:
    """Publish and wait until a viewer poll can read it (ntfy.sh cache lag)."""
    published = publish(session_id, wss, origin=origin)
    try:
        found = lookup_until_ready(
            session_id, origin=origin, attempts=attempts, delay=0.4
        )
        return found
    except SessionNotPublished:
        return published
