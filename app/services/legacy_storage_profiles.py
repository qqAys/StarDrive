"""One-time import of app_settings from before storage_profiles existed."""

import json
from cryptography.fernet import InvalidToken

from app.crud.system_crud import AppSettingCRUD, StorageProfileCRUD
from app.storage.builtin import default_provider, registry
from app.storage.drivers.aliyun_oss.config import DRIVER_ID, OSSConfig


async def bootstrap_profiles(session, decrypt, encrypt):
    previous = await AppSettingCRUD.get_value(session, "storage.current_backend")
    raw = await AppSettingCRUD.get_value(session, "storage.oss.config")
    legacy = None
    if raw:
        try:
            data = json.loads(raw)
            secret = decrypt({"access_key_secret": data.pop("access_key_secret")})
            legacy = OSSConfig(**data, **secret)
        except (AttributeError, KeyError, TypeError, ValueError, InvalidToken) as exc:
            if previous == DRIVER_ID:
                raise ValueError("Cannot read active legacy storage settings") from exc

    await StorageProfileCRUD.create(
        session,
        name="Local storage",
        backend_type=default_provider.id,
        public_config=default_provider.public_config(default_provider.model()),
        is_active=True,
    )
    if legacy:
        provider = registry.get(DRIVER_ID)
        profile = await StorageProfileCRUD.create(
            session,
            name="Aliyun OSS",
            backend_type=provider.id,
            public_config=provider.public_config(legacy),
            encrypted_secrets=encrypt({"access_key_secret": legacy.access_key_secret}),
        )
        if previous == provider.id:
            await StorageProfileCRUD.activate(session, profile)
