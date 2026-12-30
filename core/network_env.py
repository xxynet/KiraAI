from __future__ import annotations

import os
from typing import TYPE_CHECKING

from core.logging_manager import get_logger

if TYPE_CHECKING:
    from core.config import KiraConfig
    from core.event_bus import EventBus, SystemEvent

logger = get_logger("network", "cyan")


def init_network_env(config: KiraConfig, event_bus: EventBus) -> None:
    def apply() -> None:
        network = config.get("network") or {}
        proxy = network.get("http_proxy")
        if proxy:
            if not proxy.startswith(("http://", "https://")):
                logger.warning(
                    f"Ignoring invalid http_proxy (must start with http:// or https://): {proxy}"
                )
            else:
                os.environ["HTTP_PROXY"] = proxy
                os.environ["HTTPS_PROXY"] = proxy
                logger.info(f"HTTP proxy set from config: {proxy}")
        mirror = network.get("pypi_mirror")
        if mirror and not mirror.startswith(("http://", "https://")):
            logger.warning(
                f"Ignoring invalid pypi_mirror (must start with http:// or https://): {mirror}"
            )

    async def on_config_changed(event: SystemEvent) -> None:
        if "network" in event.payload["sections"]:
            apply()

    apply()
    event_bus.subscribe("config_changed", on_config_changed)
