"""Everything a workflow needs, passed explicitly."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

from orchestrator.activity import ActivityLog
from orchestrator.backends.router import BackendRouter
from orchestrator.config import Settings
from orchestrator.models import Action, Event, utcnow
from orchestrator.repos.interfaces import Repos
from orchestrator.tools.registry import ToolRegistry


@dataclass
class Context:
    settings: Settings
    router: BackendRouter
    registry: ToolRegistry
    repos: Repos
    activity: ActivityLog
    emit: Callable[[Event], Awaitable[None]]
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    clock: Callable[[], datetime] = utcnow  # tests swap in a fake clock

    def lock(self, entity_key: str) -> asyncio.Lock:
        """One workflow at a time per entity (e.g. 'lead:L001', 'service:S102')."""
        return self._locks.setdefault(entity_key, asyncio.Lock())

    def create_action(self, action: Action) -> Action:
        stored = self.repos.actions.add(action)
        self.activity.record(stored.agent, "action_created", f"{stored.type} {stored.action_id} awaiting approval",
                             entity=stored.entity)
        return stored

    def pending_action(self, type_: str, key: str, value: str) -> Action | None:
        return next((a for a in self.repos.actions.list("pending_approval")
                     if a.type == type_ and a.entity.get(key) == value), None)
