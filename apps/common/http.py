"""Shared HTTP client for upstream APIs, plus per-request accounting of external calls.

A single ``httpx.Client`` per process keeps TLS connections alive between requests, which
cuts ~150-300 ms off every routing call after the first. ``ExternalCallLog`` records each
upstream request made while handling one API request, so responses can report exactly how many
calls to the routing/geocoding APIs were needed (the assessment asks for as few as possible).
"""

from __future__ import annotations

import threading
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import TracebackType

import httpx
from django.conf import settings

_current_log: ContextVar[ExternalCallLog | None] = ContextVar("external_call_log", default=None)
_client: httpx.Client | None = None
_client_lock = threading.Lock()


@dataclass
class ExternalCallLog:
    """Context manager collecting ``(service, url)`` for every upstream request in scope."""

    calls: list[tuple[str, str]] = field(default_factory=list)

    def __enter__(self) -> ExternalCallLog:
        self._token = _current_log.set(self)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        _current_log.reset(self._token)

    def count(self, service: str | None = None) -> int:
        return sum(1 for name, _ in self.calls if service is None or name == service)


def record_external_call(service: str, url: str) -> None:
    log = _current_log.get()
    if log is not None:
        log.calls.append((service, url))


def build_http_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(settings.HTTP_TIMEOUT_SECONDS, connect=min(5.0, settings.HTTP_TIMEOUT_SECONDS)),
        headers={"User-Agent": settings.HTTP_USER_AGENT, "Accept": "application/json"},
        transport=transport or httpx.HTTPTransport(retries=1),  # retries connection errors only
        follow_redirects=False,
    )


def get_http_client() -> httpx.Client:
    global _client  # noqa: PLW0603 - process-wide connection pool
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = build_http_client()
    return _client


def set_http_client(client: httpx.Client | None) -> None:
    """Replace the shared client (used by tests to inject ``httpx.MockTransport``)."""
    global _client  # noqa: PLW0603
    with _client_lock:
        _client = client
