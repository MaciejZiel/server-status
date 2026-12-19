"""Services found automatically: a JSON list of live sites, merged under the configured ones.

The portfolio publishes ``live.json`` with every project it links as live. The status page reads it now and
then and checks any site it does not already know, so a new live demo shows up here without editing
services.toml. Configured services always win: a listed site whose host matches a configured ``link`` or
``public_url`` (or whose id is taken) is skipped. When the list cannot be read, the last good one stays.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from collections.abc import Callable
from urllib.parse import urlparse

from .config import ServiceConfig

log = logging.getLogger(__name__)

MAX_BYTES = 64 * 1024
MAX_SERVICES = 30
_ID = re.compile(r"[^a-z0-9-]+")


def fetch_json(url: str, timeout: float = 10.0) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "server-status (+discover)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(MAX_BYTES + 1)[:MAX_BYTES])


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def parse(document: object) -> list[ServiceConfig]:
    """Valid entries of ``{"services": [{"id", "name", "url", "description"?}]}``; others are skipped."""
    items = document.get("services") if isinstance(document, dict) else None
    if not isinstance(items, list):
        raise ValueError("expected an object with a services list")
    found: list[ServiceConfig] = []
    for item in items[:MAX_SERVICES]:
        if not isinstance(item, dict):
            continue
        url, name = item.get("url"), item.get("name")
        if not isinstance(url, str) or not url.startswith("https://") or not _host(url):
            continue
        if not isinstance(name, str) or not name.strip():
            continue
        raw_id = item.get("id") if isinstance(item.get("id"), str) else name
        sid = _ID.sub("-", str(raw_id).lower()).strip("-")[:40]
        description = item.get("description")
        found.append(
            ServiceConfig(
                id=sid or _host(url),
                name=name.strip()[:60],
                health_url=url,
                description=description.strip()[:120] if isinstance(description, str) else "",
                link=url,
            )
        )
    return found


def merge(configured: tuple[ServiceConfig, ...], found: list[ServiceConfig]) -> tuple[ServiceConfig, ...]:
    ids = {s.id for s in configured}
    hosts = {_host(u) for s in configured for u in (s.link, s.public_url) if u}
    extra: list[ServiceConfig] = []
    for svc in found:
        if svc.id in ids or _host(svc.link) in hosts:
            continue
        ids.add(svc.id)
        hosts.add(_host(svc.link))
        extra.append(svc)
    return configured + tuple(extra)


class Discovery:
    """Keeps ``target.services`` = configured services + discovered ones."""

    def __init__(
        self,
        url: str,
        configured: tuple[ServiceConfig, ...],
        apply: Callable[[tuple[ServiceConfig, ...]], None],
        fetch: Callable[[str], object] = fetch_json,
    ) -> None:
        self._url = url
        self._configured = configured
        self._apply = apply
        self._fetch = fetch
        self.found: list[ServiceConfig] = []

    def run_once(self) -> None:
        try:
            found = parse(self._fetch(self._url))
        except Exception as exc:  # network, JSON or shape: keep the last good list
            log.warning("service discovery failed, keeping %d found service(s): %s", len(self.found), exc)
            return
        added = {s.id for s in found} - {s.id for s in self.found}
        self.found = found
        services = merge(self._configured, found)
        self._apply(services)
        if added:
            log.info("discovered service(s): %s", ", ".join(sorted(added)))
