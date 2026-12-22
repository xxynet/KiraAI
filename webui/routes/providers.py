from urllib.parse import quote

from fastapi import Depends, HTTPException, status
from fastapi.responses import FileResponse

from core.auth import (
    LoginSessionExpired,
    LoginSessionLimitExceeded,
    LoginSessionNotFound,
)
from core.config import ConfigError
from core.logging_manager import get_logger
from core.provider import ModelType, RemoteModelInfo
from webui.models import (
    HealthCheckResponse,
    ModelCreateRequest,
    ModelSyncRequest,
    ModelUpdateRequest,
    OAuthLoginPollRequest,
    OAuthLoginStartRequest,
    ProviderBase,
    ProviderResponse,
    ProviderStatusUpdateRequest,
)
from webui.routes.auth import require_auth
from webui.routes.base import RouteDefinition, Routes
from webui.utils import _generate_id, schema_to_dict

logger = get_logger("webui", "blue")


class ProvidersRoutes(Routes):
    def __init__(self, app, lifecycle):
        super().__init__(app, lifecycle)
        self._providers: dict[str, ProviderResponse] = {}

    def get_routes(self):
        return [
            RouteDefinition(
                path="/api/provider-types",
                methods=["GET"],
                endpoint=self.get_provider_types,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/provider-types/{provider_type}/icon",
                methods=["GET"],
                endpoint=self.get_provider_type_icon,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/login/oauth/{provider_type}",
                methods=["POST"],
                endpoint=self.start_oauth_login,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/login/oauth/session/{session_id}",
                methods=["POST"],
                endpoint=self.poll_oauth_login,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/login/oauth/session/{session_id}",
                methods=["DELETE"],
                endpoint=self.cancel_oauth_login,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/schema/{provider_type}",
                methods=["GET"],
                endpoint=self.get_provider_schema,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers",
                methods=["GET"],
                endpoint=self.list_providers,
                response_model=list[ProviderResponse],
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers",
                methods=["POST"],
                endpoint=self.create_provider,
                response_model=ProviderResponse,
                status_code=status.HTTP_201_CREATED,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}",
                methods=["GET"],
                endpoint=self.get_provider,
                response_model=ProviderResponse,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}",
                methods=["PUT"],
                endpoint=self.update_provider,
                response_model=ProviderResponse,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/status",
                methods=["PATCH"],
                endpoint=self.update_provider_status,
                response_model=ProviderResponse,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models",
                methods=["POST"],
                endpoint=self.add_model,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models",
                methods=["GET"],
                endpoint=self.get_models,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models/sync/{model_type}",
                methods=["POST"],
                endpoint=self.sync_models,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models/{model_type}/{model_id:path}",
                methods=["PUT"],
                endpoint=self.update_model,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models/{model_type}/{model_id:path}",
                methods=["DELETE"],
                endpoint=self.delete_model,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/models/{model_type}/{model_id:path}/health-check",
                methods=["POST"],
                endpoint=self.health_check,
                response_model=HealthCheckResponse,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/model-metadata",
                methods=["GET"],
                endpoint=self.lookup_model_metadata,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}/remote-models",
                methods=["GET"],
                endpoint=self.fetch_remote_models,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
            RouteDefinition(
                path="/api/providers/{provider_id}",
                methods=["DELETE"],
                endpoint=self.delete_provider,
                status_code=status.HTTP_204_NO_CONTENT,
                tags=["providers"],
                dependencies=[Depends(require_auth)],
            ),
        ]

    def _get_provider_type_display(
        self, provider_type: str
    ) -> tuple[str, dict[str, dict[str, str]]]:
        if self.lifecycle and self.lifecycle.provider_manager:
            manifest = self.lifecycle.provider_manager.get_manifest(provider_type)
            return manifest.get("display_name") or provider_type, manifest.get(
                "locales"
            ) or {}
        return provider_type, {}

    def _get_provider_type_icon(
        self, provider_type: str, dark: bool = False
    ) -> str | None:
        if not self.lifecycle or not self.lifecycle.provider_manager:
            return None
        if not self.lifecycle.provider_manager.get_icon_path(provider_type, dark=dark):
            return None
        suffix = "?dark=true" if dark else ""
        return f"/api/provider-types/{quote(provider_type, safe='')}/icon{suffix}"

    def _provider_response(
        self, provider_info, status_value: str, model_config: dict
    ) -> ProviderResponse:
        type_display_name, type_locales = self._get_provider_type_display(
            provider_info.provider_type
        )
        return ProviderResponse(
            id=provider_info.provider_id,
            name=provider_info.provider_name,
            type=provider_info.provider_type,
            status=status_value,
            config=provider_info.provider_config,
            model_config=model_config,
            supported_model_types=self._get_supported_model_types(
                provider_info.provider_id
            ),
            locales=type_locales,
            type_display_name=type_display_name,
            type_locales=type_locales,
            type_icon=self._get_provider_type_icon(provider_info.provider_type),
            type_icon_dark=self._get_provider_type_icon(
                provider_info.provider_type, dark=True
            ),
        )

    def _get_supported_model_types(self, provider_id: str) -> list[str]:
        if not self.lifecycle or not self.lifecycle.provider_manager:
            return []
        try:
            providers_config = self.lifecycle.kira_config.get("providers", {}) or {}
            provider_cfg = providers_config.get(provider_id) or {}
            provider_format = provider_cfg.get("format")
            if not provider_format:
                return []
            provider_cls = self.lifecycle.provider_manager.get_provider_class(
                provider_format
            )
            if not provider_cls:
                return []
            models_attr = getattr(provider_cls, "models", None)
            if not models_attr:
                return []
            supported: list[str] = []
            for key in models_attr:
                type_key = getattr(key, "value", None)
                if not type_key:
                    type_key = str(key)
                if isinstance(type_key, str):
                    supported.append(type_key)
            return supported
        except Exception as e:
            logger.error(
                f"Failed to get supported model types for provider {provider_id}: {e}"
            )
            return []

    async def get_provider_types(self, details: bool = False):
        try:
            if not self.lifecycle or not self.lifecycle.provider_manager:
                logger.warning("Provider manager not available for get_provider_types")
                return []
            provider_manager = self.lifecycle.provider_manager
            if not details:
                return provider_manager.get_provider_types()
            return [
                {
                    "id": provider_type,
                    "display_name": manifest.get("display_name") or provider_type,
                    "description": manifest.get("description") or "",
                    "locales": manifest.get("locales") or {},
                    "icon": self._get_provider_type_icon(provider_type),
                    "icon_dark": self._get_provider_type_icon(provider_type, dark=True),
                }
                for provider_type in provider_manager.get_provider_types()
                for manifest in [provider_manager.get_manifest(provider_type)]
            ]
        except Exception as e:
            logger.error(f"Error getting provider types: {e}")
            return []

    async def get_provider_type_icon(self, provider_type: str, dark: bool = False):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=404, detail="Provider manager not available"
            )
        icon_path = self.lifecycle.provider_manager.get_icon_path(
            provider_type, dark=dark
        )
        if not icon_path:
            raise HTTPException(status_code=404, detail="Provider icon not found")
        return FileResponse(icon_path, headers={"Cache-Control": "no-cache"})

    async def get_provider_schema(self, provider_type: str):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=404, detail="Provider manager not available"
            )

        schema = self.lifecycle.provider_manager.get_schema(provider_type)
        if not schema:
            raise HTTPException(
                status_code=404,
                detail=f"Schema not found for provider type: {provider_type}",
            )

        provider_fields = schema.get("provider_config") or []
        model_fields_root = schema.get("model_config") or {}

        provider_config_dict = schema_to_dict(provider_fields)
        model_config_dict = {
            model_type: schema_to_dict(fields)
            for model_type, fields in model_fields_root.items()
        }

        manifest = self.lifecycle.provider_manager.get_manifest(provider_type)
        return {
            "login_method": manifest.get("login_method"),
            "login_ui": manifest.get("login_ui"),
            "provider_config": provider_config_dict,
            "model_config": model_config_dict,
        }

    async def start_oauth_login(
        self, provider_type: str, payload: OAuthLoginStartRequest
    ):
        providers = getattr(self.lifecycle, "provider_manager", None)
        provider_cls = providers and providers.get_provider_class(provider_type)
        if not provider_cls:
            raise HTTPException(status_code=404, detail="Provider type not found")
        if providers.get_manifest(provider_type).get("login_method") != "oauth":
            raise HTTPException(
                status_code=400, detail="Provider does not support OAuth login"
            )
        try:
            handler = provider_cls.create_oauth_login_handler(payload.config)
            if handler is None:
                raise HTTPException(
                    status_code=500, detail="OAuth login handler is unavailable"
                )
            session_id, result = await self.lifecycle.login_session_manager.start(
                handler
            )
        except LoginSessionLimitExceeded as exc:
            raise HTTPException(
                status_code=429, detail="Too many login sessions"
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "session_id": session_id,
            "authorization_url": result.authorization_url,
            "listening": result.listening,
            "poll_interval": result.poll_interval,
            "expires_in": result.expires_in,
        }

    async def poll_oauth_login(self, session_id: str, payload: OAuthLoginPollRequest):
        try:
            return await self.lifecycle.login_session_manager.poll(
                session_id, callback_url=payload.callback_url
            )
        except LoginSessionExpired:
            return {"status": "expired", "config_patch": {}, "message": ""}
        except LoginSessionNotFound as exc:
            raise HTTPException(
                status_code=404, detail="OAuth login session not found"
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def cancel_oauth_login(self, session_id: str):
        await self.lifecycle.login_session_manager.cancel(session_id)
        return {"success": True}

    async def list_providers(self):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            return list(self._providers.values())

        providers = []
        configured_providers = self.lifecycle.kira_config.get("providers", {})

        for provider_id in configured_providers:
            provider_info = self.lifecycle.provider_manager.get_provider_info(
                provider_id
            )
            if not provider_info:
                continue
            is_active = (
                self.lifecycle.provider_manager.get_provider(provider_id) is not None
            )
            config = self.lifecycle.kira_config.get("providers", {}).get(
                provider_id, {}
            )
            providers.append(
                self._provider_response(
                    provider_info,
                    "active" if is_active else "inactive",
                    config.get("model_config", {}),
                )
            )
        return providers

    async def create_provider(self, payload: ProviderBase):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            provider_id = _generate_id()
            provider_data = payload.model_dump()
            provider_data["id"] = provider_id
            provider_data["model_config"] = {}
            provider = ProviderResponse(**provider_data)
            self._providers[provider_id] = provider
            return provider

        provider_id = _generate_id()
        provider_type = payload.type
        try:
            generated_config = self.lifecycle.provider_manager.generate_provider_config(
                provider_type, provider_id
            )
            if not generated_config:
                raise HTTPException(
                    status_code=400,
                    detail=f"Failed to generate config for type {provider_type}",
                )
            if payload.config:
                generated_config["provider_config"].update(payload.config)
            if payload.name:
                generated_config["name"] = payload.name
            generated_config["status"] = payload.status
            self.lifecycle.kira_config["providers"][provider_id] = generated_config
            self.lifecycle.kira_config.save_config()
            config_for_instantiation = generated_config.copy()
            self.lifecycle.provider_manager.set_provider(
                provider_id, config_for_instantiation
            )
            provider_info = self.lifecycle.provider_manager.get_provider_info(
                provider_id
            )
            if not provider_info:
                raise HTTPException(
                    status_code=500, detail="Failed to read created provider"
                )
            return await self.get_provider(provider_id)
        except Exception as e:
            logger.error(f"Error creating provider: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    async def get_provider(self, provider_id: str):
        if self.lifecycle and self.lifecycle.provider_manager:
            provider_inst = self.lifecycle.provider_manager.get_provider(provider_id)
            provider_info = self.lifecycle.provider_manager.get_provider_info(
                provider_id
            )
            if not provider_info:
                raise HTTPException(status_code=404, detail="Provider not found")
            config = self.lifecycle.kira_config.get("providers", {}).get(
                provider_id, {}
            )
            return self._provider_response(
                provider_info,
                "active" if provider_inst else "inactive",
                config.get("model_config", {}),
            )
        provider = self._providers.get(provider_id)
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found")
        return provider

    async def update_provider(self, provider_id: str, payload: ProviderBase):
        if self.lifecycle and self.lifecycle.provider_manager:
            config = self.lifecycle.kira_config.get("providers", {}).get(provider_id)
            if not config:
                raise HTTPException(status_code=404, detail="Provider not found")
            if payload.config:
                config["provider_config"].update(payload.config)
            if payload.name:
                config["name"] = payload.name
            if "status" in payload.model_fields_set:
                config["status"] = payload.status
            self.lifecycle.kira_config["providers"][provider_id] = config
            self.lifecycle.kira_config.save_config()
            config_for_instantiation = config.copy()
            self.lifecycle.provider_manager.set_provider(
                provider_id, config_for_instantiation
            )
            await self.lifecycle.provider_manager.wait_for_client_cleanup()
            provider_info = self.lifecycle.provider_manager.get_provider_info(
                provider_id
            )
            if not provider_info:
                raise HTTPException(
                    status_code=500, detail="Failed to read updated provider"
                )
            return await self.get_provider(provider_id)
        provider = self._providers.get(provider_id)
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found")
        updated = provider.model_copy(update=payload.model_dump(exclude_unset=True))
        self._providers[provider_id] = updated
        return updated

    async def update_provider_status(
        self, provider_id: str, payload: ProviderStatusUpdateRequest
    ):
        if self.lifecycle and self.lifecycle.provider_manager:
            config = self.lifecycle.kira_config.get("providers", {}).get(provider_id)
            if not config:
                raise HTTPException(status_code=404, detail="Provider not found")
            had_status = "status" in config
            previous_status = config.get("status")
            config["status"] = payload.status
            try:
                self.lifecycle.kira_config.save_config(raise_on_error=True)
            except (ConfigError, OSError) as e:
                if had_status:
                    config["status"] = previous_status
                else:
                    config.pop("status", None)
                raise HTTPException(
                    status_code=500, detail="Failed to save provider status"
                ) from e
            self.lifecycle.provider_manager.set_provider(provider_id, config)
            await self.lifecycle.provider_manager.wait_for_client_cleanup()
            return await self.get_provider(provider_id)
        provider = self._providers.get(provider_id)
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found")
        updated = provider.model_copy(update={"status": payload.status})
        self._providers[provider_id] = updated
        return updated

    async def _change_model(self, operation, **kwargs):
        try:
            result = operation(**kwargs)
            await self.lifecycle.provider_manager.wait_for_client_cleanup()
            return result
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except (ConfigError, OSError) as e:
            raise HTTPException(
                status_code=500, detail="Failed to save model configuration"
            ) from e

    async def add_model(self, provider_id: str, payload: ModelCreateRequest):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        model_type = payload.model_type
        model_name = payload.model_name.strip()
        if not model_type or not model_name:
            raise HTTPException(
                status_code=400, detail="model_type and model_name are required"
            )
        model_id = await self._change_model(
            self.lifecycle.provider_manager.register_model,
            provider_id=provider_id,
            model_type=model_type,
            model_name=model_name,
            config=payload.config or {},
            metadata=payload.metadata,
        )
        if not model_id:
            raise HTTPException(status_code=404, detail="Provider not found")
        return {"success": True, "model_id": model_id}

    async def get_models(self, provider_id: str):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        models = self.lifecycle.provider_manager.get_models(provider_id)
        return models

    async def update_model(
        self,
        provider_id: str,
        model_type: str,
        model_id: str,
        payload: ModelUpdateRequest,
    ):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        success = await self._change_model(
            self.lifecycle.provider_manager.update_model,
            provider_id=provider_id,
            model_type=model_type,
            model_id=model_id,
            model_name=payload.model_name,
            config=payload.config if "config" in payload.model_fields_set else None,
            metadata=payload.metadata,
        )
        if not success:
            raise HTTPException(status_code=404, detail="Model not found")
        return {"success": True}

    async def delete_model(self, provider_id: str, model_type: str, model_id: str):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        success = await self._change_model(
            self.lifecycle.provider_manager.delete_model,
            provider_id=provider_id,
            model_type=model_type,
            model_id=model_id,
        )
        if not success:
            raise HTTPException(status_code=404, detail="Model not found")
        return {"success": True}

    async def delete_provider(self, provider_id: str):
        if self.lifecycle and self.lifecycle.provider_manager:
            found = False
            if provider_id in self.lifecycle.provider_manager._providers:
                del self.lifecycle.provider_manager._providers[provider_id]
                found = True
            if provider_id in self.lifecycle.kira_config.get("providers", {}):
                del self.lifecycle.kira_config["providers"][provider_id]
                self.lifecycle.kira_config.save_config()
                found = True
            if not found:
                raise HTTPException(status_code=404, detail="Provider not found")
            self.lifecycle.provider_manager.reload_model_clients(
                provider_id, remove=True
            )
            await self.lifecycle.provider_manager.wait_for_client_cleanup()
            return
        if provider_id not in self._providers:
            raise HTTPException(status_code=404, detail="Provider not found")
        self._providers.pop(provider_id, None)
        return

    async def sync_models(
        self, provider_id: str, model_type: str, payload: ModelSyncRequest
    ):
        """Batch sync upstream names while retaining existing internal model IDs."""
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        result = await self._change_model(
            self.lifecycle.provider_manager.sync_models,
            provider_id=provider_id,
            model_type=model_type,
            add_models=[RemoteModelInfo(id=name) for name in payload.add_ids]
            + payload.add_models,
            delete_ids=payload.delete_ids,
            config=payload.config or {},
        )
        if result["errors"]:
            logger.warning(
                f"Sync models for {provider_id} had errors: {result['errors']}"
            )
        return result

    async def health_check(self, provider_id: str, model_type: str, model_id: str):
        """Test model availability by sending a simple prompt."""
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        result = await self.lifecycle.provider_manager.health_check(
            provider_id=provider_id,
            model_type=model_type,
            model_id=model_id,
        )
        return HealthCheckResponse(**result)

    async def lookup_model_metadata(
        self, provider_id: str, model_type: ModelType, model_name: str
    ):
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        if not model_name.strip():
            raise HTTPException(status_code=422, detail="model_name must not be empty")
        try:
            metadata = await self.lifecycle.provider_manager.lookup_model_metadata(
                provider_id, model_type, model_name.strip()
            )
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return metadata.to_dict()

    async def fetch_remote_models(
        self, provider_id: str, model_type: ModelType = ModelType.LLM
    ):
        """Fetch available models from a provider's remote API."""
        if not self.lifecycle or not self.lifecycle.provider_manager:
            raise HTTPException(
                status_code=500, detail="Provider manager not available"
            )
        try:
            models = await self.lifecycle.provider_manager.fetch_remote_models(
                provider_id, model_type
            )
            return {"models": [model.to_public_dict() for model in models]}
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(
                f"Error fetching remote models for provider {provider_id}: {e}"
            )
            raise HTTPException(status_code=500, detail=str(e))
