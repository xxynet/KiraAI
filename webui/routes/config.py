import asyncio
from copy import deepcopy

from fastapi import Depends, HTTPException

from core.agent.subagent_manager import validate_subagent_config
from core.chat.message_history_cleanup import validate_cleanup_config
from core.config import ConfigError
from core.event_bus import SystemEvent
from core.logging_manager import get_logger, validate_logging_config
from core.provider.model_identity import normalize_default_models
from webui.login_security import LoginSecurity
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
                "security",
                "locale",
            )
        }

    async def get_configuration(self):
        config = self.lifecycle.kira_config
        manager = self.lifecycle.provider_manager
        if manager is None:
            raise HTTPException(
                status_code=503, detail="Provider manager not available"
            )
        providers = []
        provider_models = {}
        for info in manager.get_provider_infos():
            provider_id = info.provider_id
            providers.append({"id": provider_id, "name": info.provider_name})
            try:
                models = manager.get_models(provider_id)
            except Exception as exc:
                logger.error(f"Error getting models for provider {provider_id}: {exc}")
                models = None
            provider_models[provider_id] = (
                models or config["providers"][provider_id].get("model_config") or {}
            )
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
            "security",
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
        try:
            if "security" in changes:
                changes["security"] = LoginSecurity.apply_patch(
                    config.get("security", {}), changes["security"]
                )
            if "message_history_cleanup" in bot_config:
                validate_cleanup_config(bot_config["message_history_cleanup"])
            if "subagent" in bot_config:
                validate_subagent_config(bot_config["subagent"])
            if "logging" in changes and changes["logging"] != config.get("logging"):
                validate_logging_config(changes["logging"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "models" in changes:
            changes["models"] = deepcopy(changes["models"])
            normalize_default_models(config.get("providers", {}), changes["models"])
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
