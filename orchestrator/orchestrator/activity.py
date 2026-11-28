"""Activity log: every AI call, tool call, guardrail result and action, for the agent activity panel."""

from __future__ import annotations

import logging

from orchestrator.models import ActivityEvent, ActivityKind
from orchestrator.repos.interfaces import ActivityRepo

log = logging.getLogger("lazarus.activity")


class ActivityLog:
    def __init__(self, repo: ActivityRepo):
        self._repo = repo

    def record(
        self,
        agent: str,
        kind: ActivityKind,
        summary: str,
        *,
        entity: dict[str, str] | None = None,
        backend: str | None = None,
        duration_ms: int | None = None,
    ) -> ActivityEvent:
        ev = self._repo.add(
            ActivityEvent(agent=agent, kind=kind, summary=summary, entity=entity or {}, backend=backend, duration_ms=duration_ms)
        )
        log.info("[%d] %s %s: %s", ev.id, agent, kind, summary)
        return ev

    def since(self, event_id: int) -> list[ActivityEvent]:
        return self._repo.since(event_id)
