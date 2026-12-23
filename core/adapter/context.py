from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .adapter_info import AdapterInfo

if TYPE_CHECKING:
    from .base import BaseAdapter


@dataclass
class AdapterContext:
    """Dependencies supplied to an adapter instance."""

    info: AdapterInfo
    event_queue: asyncio.Queue
    config_updater: Callable[[BaseAdapter, dict], Awaitable[None]] | None = None
