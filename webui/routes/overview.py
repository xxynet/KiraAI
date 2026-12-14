import os
import time

import psutil
from fastapi import Depends

from core.logging_manager import get_logger
from webui.models import OverviewResponse
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes

logger = get_logger("webui", "blue")


class OverviewRoutes(Routes):
    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/overview",
                methods=["GET"],
                endpoint=self.get_overview,
                response_model=OverviewResponse,
                tags=["overview"],
                dependencies=[Depends(require_auth)],
            ),
        ]

    async def get_overview(self):
        runtime_duration = 0
        if self.lifecycle and self.lifecycle.stats:
            started_ts = self.lifecycle.stats.get_stats("started_ts")
            if started_ts:
                runtime_duration = int(time.time()) - started_ts

        memory_usage = 0
        total_memory = 0
        try:
            process = psutil.Process(os.getpid())
            memory_info = process.memory_info()
            memory_usage = int(memory_info.rss / (1024 * 1024))
            total_memory = int(psutil.virtual_memory().total / (1024 * 1024))
        except Exception as e:
            logger.warning(f"Failed to get memory info: {e}")

        total_adapters = 0
        active_adapters = 0
        if self.lifecycle and getattr(self.lifecycle, "adapter_manager", None):
            try:
                adapter_mgr = self.lifecycle.adapter_manager
                adapter_infos = adapter_mgr.get_adapters_info()
                total_adapters = len(adapter_infos)
                running_adapters = set(adapter_mgr.get_adapters().keys())
                active_adapters = len(
                    [
                        info
                        for info in adapter_infos
                        if info.enabled and info.name in running_adapters
                    ]
                )
            except Exception as e:
                logger.error(f"Failed to collect adapter stats for overview: {e}")

        total_providers = 0
        active_providers = 0
        if self.lifecycle and getattr(self.lifecycle, "provider_manager", None):
            try:
                providers_config = self.lifecycle.kira_config.get("providers", {}) or {}
                total_providers = len(providers_config)
                active_providers = len(
                    [
                        provider_id
                        for provider_id in providers_config
                        if provider_id in self.lifecycle.provider_manager._providers
                    ]
                )
            except Exception as e:
                logger.error(f"Failed to collect provider stats for overview: {e}")

        total_messages = 0
        if self.lifecycle and getattr(self.lifecycle, "stats", None):
            try:
                message_stats = self.lifecycle.stats.get_stats("messages") or {}
                total_messages = int(message_stats.get("total_messages", 0) or 0)
            except Exception as e:
                logger.error(f"Failed to collect message stats for overview: {e}")

        widgets = []
        if self.lifecycle and getattr(self.lifecycle, "plugin_manager", None):
            try:
                widgets = self.lifecycle.plugin_manager.get_all_widgets()
            except Exception as e:
                logger.error(f"Failed to collect plugin widgets for overview: {e}")

        # --- Message distribution charts (last 24 hours) ---
        message_hourly = []
        message_by_platform = []
        if self.lifecycle and getattr(self.lifecycle, "db_service", None):
            try:
                since_ts = int(time.time()) - 86400  # 24 hours ago
                message_hourly = (
                    await self.lifecycle.db_service.get_message_hourly_counts(since_ts)
                )
                message_by_platform = (
                    await self.lifecycle.db_service.get_message_platform_counts(
                        since_ts
                    )
                )
            except Exception as e:
                logger.error(f"Failed to collect message distribution stats: {e}")

        # --- LLM usage summary (last 24 hours) ---
        llm_summary = {}
        if self.lifecycle and getattr(self.lifecycle, "db_service", None):
            try:
                since_ts = int(time.time()) - 86400
                llm_summary = await self.lifecycle.db_service.get_llm_summary(since_ts)
            except Exception as e:
                logger.error(f"Failed to collect LLM summary stats: {e}")

        # --- Main-model cache hit rate (last 24 hours) ---
        cache_hit_hourly = []
        cache_hit_since_ts = 0
        cache_hit_avg = None
        if self.lifecycle and getattr(self.lifecycle, "db_service", None):
            try:
                # Hour-align the window so these backend buckets match the 24
                # hourly buckets the frontend renders (current hour included).
                # Using now - 86400 would include a partial bucket one hour
                # earlier, which the frontend drops while it still skews avg.
                now = int(time.time())
                since_ts = now - now % 3600 - 23 * 3600
                cache_hit_since_ts = since_ts
                cache_hit_hourly = (
                    await self.lifecycle.db_service.get_main_cache_hit_hourly(
                        since_ts, since_ts + 24 * 3600
                    )
                )
                total_cached = sum(point["cached_tokens"] for point in cache_hit_hourly)
                total_input = sum(point["input_tokens"] for point in cache_hit_hourly)
                if total_input > 0:
                    cache_hit_avg = round(total_cached / total_input * 100, 2)
            except Exception as e:
                logger.error(f"Failed to collect cache hit stats: {e}")

        return OverviewResponse(
            total_adapters=total_adapters,
            active_adapters=active_adapters,
            total_providers=total_providers,
            active_providers=active_providers,
            total_messages=total_messages,
            runtime_duration=runtime_duration,
            memory_usage=memory_usage,
            total_memory=total_memory,
            widgets=widgets,
            message_hourly=message_hourly,
            message_by_platform=message_by_platform,
            llm_summary=llm_summary,
            cache_hit_hourly=cache_hit_hourly,
            cache_hit_since_ts=cache_hit_since_ts,
            cache_hit_avg=cache_hit_avg,
        )
