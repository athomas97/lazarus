"""Fast fallbacks when the Wi-Fi drops.

Every external call (vPIC, VinAudit, eBay, Wikimedia, Claude) checks ``online()`` first.
When a call fails because the network is unreachable or times out, ``report()`` pauses all
external calls for PAUSE_SECONDS, so the demo falls back instantly (cached data, offline
VIN decode, templates, drawn car diagram) instead of waiting on a timeout for every request.
"""

from __future__ import annotations

import logging
import time

import httpx

from . import config

log = logging.getLogger(__name__)
PAUSE_SECONDS = 60.0
_paused_until = 0.0


def online() -> bool:
    return config.ONLINE and time.monotonic() >= _paused_until


def report(exc: BaseException) -> None:
    """Call from an except block. Pauses external calls if the error means 'no network'."""
    global _paused_until
    no_network = isinstance(exc, httpx.TransportError) and not isinstance(exc, httpx.TimeoutException)
    try:
        import anthropic

        no_network = no_network or isinstance(exc, anthropic.APIConnectionError)
    except ImportError:
        pass
    if no_network:
        _paused_until = time.monotonic() + PAUSE_SECONDS
        log.warning("Network unreachable: using offline fallbacks for %.0f s", PAUSE_SECONDS)


def reset() -> None:
    global _paused_until
    _paused_until = 0.0
