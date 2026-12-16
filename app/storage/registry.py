"""Only providers explicitly registered by the application can be used."""

import re

from app.storage.provider import DriverSchema, StorageProvider


class StorageRegistry:
    def __init__(self):
        self._providers: dict[str, StorageProvider] = {}

    def register(self, provider: StorageProvider) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", provider.id):
            raise ValueError("Invalid storage driver identifier")
        if provider.id in self._providers:
            raise ValueError(f"Duplicate storage driver: {provider.id}")
        public = set()
        names = set()
        for spec in provider.schema().fields:
            if spec.name in names or (
                spec.visible_if and spec.visible_if[0] not in public
            ):
                raise ValueError("Duplicate field or invalid visibility condition")
            if spec.sensitive:
                if (
                    spec.kind not in ("string", "password")
                    or spec.default
                    or spec.readonly
                ):
                    raise ValueError("Secrets require blank editable text fields")
            else:
                public.add(spec.name)
            names.add(spec.name)
        self._providers[provider.id] = provider

    def providers(self) -> tuple[StorageProvider, ...]:
        return tuple(self._providers.values())

    def get(self, driver_id: str) -> StorageProvider:
        if driver_id not in self._providers:
            raise ValueError("Unsupported storage backend")
        return self._providers[driver_id]

    def schema(self, driver_id: str) -> DriverSchema:
        return self.get(driver_id).schema()

    def available(self, driver_id: str) -> bool:
        return (
            driver_id in self._providers
            and not self.get(driver_id).unavailable_reason()
        )

    def require(self, driver_id: str) -> StorageProvider:
        provider = self.get(driver_id)
        reason = provider.unavailable_reason()
        if reason:
            raise ValueError(reason)
        return provider
