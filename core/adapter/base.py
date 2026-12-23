from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, TypeAlias, TypeVar

from deprecated import deprecated

from .access import AccessController
from .context import AdapterContext

if TYPE_CHECKING:
    from core.auth import QRCodeLoginHandler


AdapterTargetId: TypeAlias = int | str
AdapterT = TypeVar("AdapterT", bound="BaseAdapter")
CapabilityT = TypeVar("CapabilityT", bound="BaseCapability[Any]")


class BaseAdapter(ABC):
    """Own one object per capability kind and their shared lifecycle.

    Subclasses decide which objects to register from their own configuration.
    The manager drives optional capability hooks around the adapter lifetime.
    Shared client resources remain owned by the adapter.
    """

    def __init__(self, ctx: AdapterContext) -> None:
        self.ctx = ctx
        self.info = ctx.info
        self.config = ctx.info.config
        self._legacy_message_types: list[str] | None = None
        self._event_queue = ctx.event_queue
        self.access = AccessController()
        self._capabilities: dict[type[BaseCapability[Any]], BaseCapability[Any]] = {}

    async def update_config(self, patch: dict) -> None:
        """Persist adapter-owned state without restarting this instance."""
        if self.ctx.config_updater is None:
            raise RuntimeError("Adapter is not managed by an AdapterManager")
        await self.ctx.config_updater(self, patch)

    @property
    @deprecated(
        "message_types is deprecated; use IMCapability.get_message_metadata().supported_elements instead"
    )
    def message_types(self) -> list[str]:
        """Expose the live IM declaration for existing plugins without loading resources."""
        from .capabilities import IMCapability

        try:
            im = self.get_capability(IMCapability)
        except ValueError:
            if self._legacy_message_types is None:
                self._legacy_message_types = []
            return self._legacy_message_types
        return im._supported_elements

    @message_types.setter
    @deprecated(
        "message_types is deprecated; use IMCapability.get_message_metadata().supported_elements instead"
    )
    def message_types(self, value: list[str]) -> None:
        from .capabilities import IMCapability

        try:
            im = self.get_capability(IMCapability)
        except ValueError:
            self._legacy_message_types = value
        else:
            im._supported_elements = value

    @property
    def capabilities(self) -> Mapping[type[BaseCapability[Any]], BaseCapability[Any]]:
        """Expose registered objects without allowing registry mutation."""
        return MappingProxyType(self._capabilities)

    def register_capability(
        self,
        capability_type: type[CapabilityT],
        capability: CapabilityT,
    ) -> CapabilityT:
        """Register an owned instance under its type and return that instance.

        The registered type also scopes this object's access policies.
        """
        self._validate_capability_registration(capability_type, capability)
        capability._capability_type = capability_type
        self._capabilities[capability_type] = capability
        return capability

    def unregister_capability(
        self,
        capability_type: type[CapabilityT],
        capability: CapabilityT,
    ) -> bool:
        """Remove only the exact registered instance; resource cleanup is separate."""
        if not isinstance(capability_type, type) or not issubclass(
            capability_type, BaseCapability
        ):
            raise TypeError("capability_type must be a BaseCapability subclass")
        if not isinstance(capability, BaseCapability):
            raise TypeError("capability must be a BaseCapability instance")
        if self._capabilities.get(capability_type) is not capability:
            return False
        del self._capabilities[capability_type]
        capability._capability_type = None
        return True

    def _validate_capability_registration(
        self,
        capability_type: type[CapabilityT],
        capability: CapabilityT,
    ) -> None:
        if not isinstance(capability_type, type) or not issubclass(
            capability_type, BaseCapability
        ):
            raise TypeError("capability_type must be a BaseCapability subclass")
        if not isinstance(capability, BaseCapability):
            raise TypeError("capability must be a BaseCapability instance")
        if not isinstance(capability, capability_type):
            raise TypeError("capability must be an instance of capability_type")
        if capability.adapter is not self:
            raise ValueError("capability belongs to another adapter")
        if capability._capability_type is not None:
            raise ValueError("capability instance is already registered")
        if capability_type in self._capabilities:
            raise ValueError("a capability of this kind is already registered")
        kinds = self._capability_kinds(capability)
        for registered in self._capabilities.values():
            if kinds & self._capability_kinds(registered):
                raise ValueError("a capability of this kind is already registered")

    def get_capability(
        self,
        capability_type: type[CapabilityT],
    ) -> CapabilityT:
        """Return the unique matching capability, or raise ValueError."""
        if not isinstance(capability_type, type) or not issubclass(
            capability_type, BaseCapability
        ):
            raise TypeError("capability_type must be a BaseCapability subclass")
        matches = [
            capability
            for capability in self._capabilities.values()
            if isinstance(capability, capability_type)
        ]
        if len(matches) != 1:
            raise ValueError(
                f"Expected one {capability_type.__name__}, found {len(matches)}"
            )
        return matches[0]

    def get_capabilities(self) -> dict[type[BaseCapability[Any]], BaseCapability[Any]]:
        """Return a snapshot of all registered capability types and instances.

        Changing the returned dict does not modify the registry; objects are shared.
        """
        return self._capabilities.copy()

    @staticmethod
    def _capability_kinds(capability: BaseCapability[Any]) -> set[type]:
        """Direct BaseCapability subclasses define kinds, including custom kinds."""
        return {
            cls for cls in type(capability).__mro__ if BaseCapability in cls.__bases__
        } or {BaseCapability}

    @classmethod
    def create_qrcode_login_handler(
        cls,
        config: dict[str, Any],
    ) -> QRCodeLoginHandler | None:
        return None

    def is_allowed(
        self,
        target_id: AdapterTargetId | None,
        *,
        capability_type: type[BaseCapability[Any]],
        permission: str,
    ) -> bool:
        return self.access.is_allowed(
            target_id, capability_type=capability_type, permission=permission
        )

    def publish(self, event: object) -> None:
        """Queue an event without interpreting capability-specific data."""
        self._event_queue.put_nowait(event)

    @abstractmethod
    async def start(self) -> None:
        """Run until stopped, cancelled, or failed; returning means the run has ended.

        The manager schedules and observes this coroutine without waiting for login.
        Implementations must release owned resources before exiting and propagate
        unrecoverable errors. Concurrent calls must not create duplicate runners.
        """
        ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    def get_client(self) -> Any: ...


class BaseCapability(ABC, Generic[AdapterT]):
    """An operation provider owned by one adapter and registered under a capability type.

    Specialize the adapter type to expose platform-specific members in editors,
    for example IMCapability[MyAdapter].
    """

    def __init__(self, adapter: AdapterT):
        self._adapter = adapter
        self._capability_type: type[BaseCapability[Any]] | None = None

    async def initialize(self) -> None:
        """Optional startup hook for native and plugin-provided capabilities.

        The default is a no-op; overriding this hook is not required. Native
        capabilities initialize before the adapter runner starts. Plugin-provided
        capabilities initialize before publication, so their capability_type is
        not available yet. Hooks must not wait for the adapter connection or
        mutate capability bindings.
        """

    async def terminate(self) -> None:
        """Optional cleanup hook; it may be implemented without initialize.

        The default is a no-op. The manager invokes this once per lifecycle,
        including partially failed initialization. Close only owned resources
        and settle owned requests and tasks. Native capabilities stay registered;
        plugin-provided capabilities are withdrawn before cleanup.
        """

    @property
    def adapter(self) -> AdapterT:
        return self._adapter

    @property
    def capability_type(self) -> type[BaseCapability[Any]]:
        if self._capability_type is None:
            raise RuntimeError("capability has not been registered")
        return self._capability_type

    def is_allowed(
        self,
        target_id: AdapterTargetId | None,
        *,
        permission: str,
    ) -> bool:
        """Check access using this object's registered capability type."""
        return self.adapter.is_allowed(
            target_id,
            capability_type=self.capability_type,
            permission=permission,
        )

    def publish(self, event: object) -> None:
        """Forward an event through the owning adapter."""
        self.adapter.publish(event)


__all__ = ["AdapterTargetId", "BaseAdapter", "BaseCapability"]
