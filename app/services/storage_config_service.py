"""Persisted, server-side storage backend profiles.

Secrets never enter NiceGUI storage. They are encrypted in the application DB
and kept in memory only while a backend profile is active.
"""

import asyncio
import base64
import hashlib
from dataclasses import dataclass
from datetime import datetime
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings
from app.core.logging import logger
from app.crud.system_crud import StorageProfileCRUD
from app.models.system_model import StorageProfile
from app.services.legacy_storage_profiles import bootstrap_profiles
from app.services.local_db_service import get_db_context
from app.storage.base import StorageBackend, StorageConfigurationError, validate_user_id
from app.storage.builtin import default_provider, registry
from app.storage.provider import StorageProfileDraft
from app.utils.time import utc_now


@dataclass(slots=True)
class StorageProfileView:
    id: str
    name: str
    backend_type: str
    is_active: bool
    public_config: dict
    has_secrets: bool
    last_tested_at: datetime | None
    last_test_success: bool | None
    last_test_message: str | None


@dataclass(slots=True)
class StorageProfileTestResult:
    success: bool
    message: str


def serialized_profile_change(method):
    @wraps(method)
    async def wrapped(self, *args, **kwargs):
        async with self._profile_lock:
            return await method(self, *args, **kwargs)

    return wrapped


class StorageConfigService:
    def __init__(self):
        self._profile_lock = asyncio.Lock()
        self.current_backend = default_provider.id
        self.current_profile: StorageProfileView | None = None
        self.current_config = default_provider.model()

    @staticmethod
    def _fernet():
        key = base64.urlsafe_b64encode(
            hashlib.sha256(settings.APP_SECRET.encode()).digest()
        )
        return Fernet(key)

    def _encrypt_secrets(self, secrets: dict | None) -> dict[str, str]:
        if not secrets:
            return {}
        fernet = self._fernet()
        return {
            key: fernet.encrypt(str(value).encode()).decode()
            for key, value in secrets.items()
            if value
        }

    def _decrypt_secrets(self, encrypted: dict | None) -> dict[str, str]:
        if not encrypted:
            return {}
        fernet = self._fernet()
        return {
            key: fernet.decrypt(str(value).encode()).decode()
            for key, value in encrypted.items()
            if value
        }

    @staticmethod
    def _profile_view(profile: StorageProfile) -> StorageProfileView:
        # Only allow declared public fields into administrator page state.
        try:
            public_keys = registry.get(profile.backend_type).public_fields
        except ValueError:
            public_keys = ()
        public = profile.public_config or {}
        return StorageProfileView(
            id=profile.id,
            name=profile.name,
            backend_type=profile.backend_type,
            is_active=profile.is_active,
            public_config={key: public[key] for key in public_keys if key in public},
            has_secrets=bool(profile.encrypted_secrets),
            last_tested_at=profile.last_tested_at,
            last_test_success=profile.last_test_success,
            last_test_message=profile.last_test_message,
        )

    async def load(self) -> None:
        async with get_db_context() as session:
            profiles = await StorageProfileCRUD.list(session)
            if not profiles:
                await bootstrap_profiles(
                    session, self._decrypt_secrets, self._encrypt_secrets
                )
                profiles = await StorageProfileCRUD.list(session)

            active = next((profile for profile in profiles if profile.is_active), None)

            if active is None:
                active = profiles[0]
                config = self._activation_config(active)
                await StorageProfileCRUD.activate(session, active)
            else:
                try:
                    provider, config = self._decode(active)
                    provider.check_ready(config)
                except ValueError:
                    # Keep the console accessible without redirecting files to a different root.
                    logger.error(
                        "Active storage profile unavailable; file operations disabled"
                    )
                    config = None
        self._set_active_profile(active, config)

    def _set_active_profile(self, profile: StorageProfile, config) -> None:
        self.current_profile = self._profile_view(profile)
        self.current_backend = profile.backend_type
        self.current_config = config

    def build_backend(self, user_id: str) -> StorageBackend:
        validate_user_id(user_id)
        if self.current_config is None:
            raise StorageConfigurationError("Active storage profile unavailable")
        return registry.require(self.current_backend).build(
            self.current_config, user_id
        )

    def _decode(self, profile: StorageProfile):
        provider = registry.require(profile.backend_type)
        try:
            secrets = self._decrypt_secrets(profile.encrypted_secrets)
            return provider, provider.decode(profile.public_config or {}, secrets)
        except (InvalidToken, TypeError, ValueError) as exc:
            raise ValueError("Invalid storage profile or credentials") from exc

    def _activation_config(self, profile: StorageProfile):
        provider, config = self._decode(profile)
        provider.check_activation(config, profile.last_test_success)
        return config

    async def list_profiles(self) -> list[StorageProfileView]:
        async with get_db_context() as session:
            return [
                self._profile_view(profile)
                for profile in await StorageProfileCRUD.list(session)
            ]

    @staticmethod
    def replacement_profile(
        profiles: list[StorageProfile], deleted_profile_id: str
    ) -> StorageProfile | None:
        candidates = [
            profile for profile in profiles if profile.id != deleted_profile_id
        ]
        preferred = next(
            (
                profile
                for profile in candidates
                if profile.backend_type == default_provider.id
            ),
            None,
        )
        return preferred or (candidates[0] if candidates else None)

    async def _prepare(self, session, draft: StorageProfileDraft):
        provider = registry.require(draft.backend_type)
        profile = None
        encrypted = {}
        if draft.profile_id:
            profile = await StorageProfileCRUD.get(session, draft.profile_id)
            if not profile:
                raise ValueError("Storage profile does not exist")
            if profile.backend_type != draft.backend_type:
                raise ValueError("Cannot change storage backend type")
            encrypted = dict(profile.encrypted_secrets or {})

        parsed = provider.validate(draft)
        updates = {
            key: getattr(parsed, key)
            for key in provider.secret_fields
            if getattr(parsed, key)
        }
        encrypted.update(self._encrypt_secrets(updates))
        return profile, StorageProfile(
            name=draft.name.strip(),
            backend_type=provider.id,
            public_config=provider.public_config(parsed),
            encrypted_secrets=encrypted,
        )

    @serialized_profile_change
    async def create_or_update_profile(
        self, draft: StorageProfileDraft
    ) -> StorageProfileView:
        async with get_db_context() as session:
            profile, prepared = await self._prepare(session, draft)
            values = dict(
                name=prepared.name,
                public_config=prepared.public_config,
                encrypted_secrets=prepared.encrypted_secrets,
            )
            if profile:
                provider = registry.require(draft.backend_type)
                provider.check_edit(profile.is_active)
                if profile.is_active:
                    config = self._activation_config(prepared)
                profile.last_test_success = None
                profile.last_tested_at = None
                profile.last_test_message = None
                profile = await StorageProfileCRUD.update(session, profile, **values)
                if profile.is_active:
                    self._set_active_profile(profile, config)
            else:
                profile = await StorageProfileCRUD.create(
                    session, backend_type=prepared.backend_type, **values
                )
            return self._profile_view(profile)

    @serialized_profile_change
    async def test_profile(
        self,
        profile_id: str | None = None,
        draft_config: StorageProfileDraft | None = None,
    ) -> StorageProfileTestResult:
        if draft_config:
            async with get_db_context() as session:
                _, prepared = await self._prepare(session, draft_config)
            return await self._test_profile_model(prepared)
        if not profile_id:
            raise ValueError("Storage profile id is required")
        async with get_db_context() as session:
            profile = await StorageProfileCRUD.get(session, profile_id)
            if not profile:
                raise ValueError("Storage profile does not exist")
            result = await self._test_profile_model(profile)
            await StorageProfileCRUD.record_test_result(
                session,
                profile,
                tested_at=utc_now(),
                success=result.success,
                message=result.message,
            )
            return result

    async def _test_profile_model(
        self, profile: StorageProfile
    ) -> StorageProfileTestResult:
        try:
            provider, config = self._decode(profile)
            provider.check_ready(config)
        except ValueError as exc:
            return StorageProfileTestResult(False, str(exc))
        try:
            probe = asyncio.create_task(
                asyncio.to_thread(provider.connection_test, config)
            )
            try:
                result = await asyncio.shield(probe)
            except asyncio.CancelledError:
                # Cancelling the page task cannot stop a blocking SDK request.
                # Keep the profile lock until the probe has finished its cleanup.
                while not probe.done():
                    try:
                        await asyncio.shield(probe)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                # Retrieve a worker failure without replacing cancellation.
                if not probe.cancelled():
                    probe.exception()
                raise
        except Exception:
            result = (False, "Storage connection check failed")
        return StorageProfileTestResult(*result)

    @serialized_profile_change
    async def activate_profile(self, profile_id: str) -> StorageProfileView:
        async with get_db_context() as session:
            profile = await StorageProfileCRUD.get(session, profile_id)
            if not profile:
                raise ValueError("Storage profile does not exist")
            config = self._activation_config(profile)
            await StorageProfileCRUD.activate(session, profile)
        self._set_active_profile(profile, config)
        return self._profile_view(profile)

    @serialized_profile_change
    async def delete_profile(self, profile_id: str) -> StorageProfileView | None:
        async with get_db_context() as session:
            profiles = await StorageProfileCRUD.list(session)
            profile = next((item for item in profiles if item.id == profile_id), None)
            if not profile:
                raise ValueError("Storage profile does not exist")
            if len(profiles) <= 1:
                raise ValueError("Cannot delete the only storage profile")

            replacement = None
            if profile.is_active:
                replacement = self.replacement_profile(profiles, profile.id)
                if replacement is None:
                    raise ValueError("Cannot delete the only storage profile")
                config = self._activation_config(replacement)
                await StorageProfileCRUD.activate(session, replacement)

            await StorageProfileCRUD.delete(session, profile)

        if replacement is not None:
            self._set_active_profile(replacement, config)
            return self._profile_view(replacement)
        return self.current_profile


storage_config = StorageConfigService()
