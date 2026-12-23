import asyncio
from copy import deepcopy

from fastapi import Depends, HTTPException

from core.chat.message_history_cleanup import validate_cleanup_config
from core.config import ConfigError
from core.event_bus import SystemEvent
from core.logging_manager import get_logger
from core.provider.model_identity import DEFAULT_MODEL_TYPES, resolve_model_reference
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes

logger = get_logger("webui", "blue")


class ConfigRoutes(Routes):
    def __init__(self, app, lifecycle):
        super().__init__(app, lifecycle)
        self._save_lock = asyncio.Lock()

    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/configuration",
                methods=["GET"],
                endpoint=self.get_configuration,
                tags=["configuration"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/configuration",
                methods=["POST"],
                endpoint=self.update_configuration,
                tags=["configuration"],
                dependencies=[Depends(require_auth)],
            ),
        ]

    @staticmethod
    def _snapshot(config) -> dict:
        return {
            key: config.get(key, {})
            for key in (
                "bot_config",
                "models",
                "logging",
                "adapters",
                "network",
                "locale",
            )
        }

    async def get_configuration(self):
        config = self.lifecycle.kira_config
        providers_config = config.get("providers", {}) or {}
        providers = []
        provider_models: dict[str, dict] = {}
        for provider_id, provider_cfg in providers_config.items():
            provider_name = (
                provider_cfg.get("name")
                or provider_cfg.get("provider_config", {}).get("name")
                or provider_id
            )
            providers.append({"id": provider_id, "name": provider_name})
            model_config: dict = {}
            if self.lifecycle.provider_manager:
                try:
                    models_from_manager = self.lifecycle.provider_manager.get_models(
                        provider_id
                    )
                    if models_from_manager:
                        model_config = models_from_manager
                except Exception as e:
                    logger.error(
                        f"Error getting models for provider {provider_id}: {e}"
                    )
            if not model_config:
                model_config = provider_cfg.get("model_config", {}) or {}
            provider_models[provider_id] = model_config
        return {
            "configuration": self._snapshot(config),
            "providers": providers,
            "provider_models": provider_models,
        }

    @staticmethod
    def _prepare_changes(config, payload: dict) -> dict:
        changes = {}
        for section in (
            "bot_config",
            "models",
            "logging",
            "network",
            "locale",
        ):
            if section not in payload:
                continue
            if not isinstance(payload[section], dict):
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid configuration: '{section}' must be an object",
                )
            changes[section] = payload[section]
        bot_config = changes.get("bot_config", {})
        if "message_history_cleanup" in bot_config:
            try:
                validate_cleanup_config(bot_config["message_history_cleanup"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "subagent" in bot_config:
            subagent_config = bot_config["subagent"]
            if not isinstance(subagent_config, dict):
                raise HTTPException(
                    status_code=400, detail="subagent must be an object"
                )
            for key, minimum in (
                ("session_retention_hours", 0),
                ("max_concurrent_per_session", 1),
            ):
                if key not in subagent_config:
                    continue
                value = subagent_config[key]
                if type(value) is not int or value < minimum:
                    raise HTTPException(
                        status_code=400,
                        detail=f"subagent.{key} must be an integer greater than or equal to {minimum}",
                    )
        if "models" in changes:
            models = deepcopy(changes["models"])
            for key, kind in DEFAULT_MODEL_TYPES.items():
                if key in models:
                    models[key] = resolve_model_reference(
                        config.get("providers", {}), models[key], kind
                    )
            changes["models"] = models
        return {
            key: value for key, value in changes.items() if config.get(key) != value
        }

    @staticmethod
    async def _save_changes(config, changes: dict) -> None:
        previous = {key: config[key] for key in changes if key in config}
        config.update(changes)
        try:
            await config.save_config_async()
        except ConfigError as exc:
            for key, value in changes.items():
                if config.get(key) is not value:
                    continue
                if key in previous:
                    config[key] = previous[key]
                else:
                    config.pop(key, None)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    async def update_configuration(self, payload: dict):
        config = self.lifecycle.kira_config
        async with self._save_lock:
            changes = self._prepare_changes(config, payload)
            if changes:
                await self._save_changes(config, changes)
                await self.lifecycle.event_bus.publish(
                    SystemEvent(
                        event_type="config_changed",
                        payload={"sections": frozenset(changes)},
                        source="webui",
                    )
                )
        return {"status": "ok", "configuration": self._snapshot(config)}
