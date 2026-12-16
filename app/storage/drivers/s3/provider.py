from urllib.parse import urlsplit
from uuid import uuid4

from app.core.i18n import _
from app.storage.provider import ConfigField, DriverSchema, StorageProvider
from .config import DRIVER_ID, S3Config, validate_endpoint, validate_s3


class S3Provider(StorageProvider[S3Config]):
    id = DRIVER_ID
    model = S3Config
    missing_credentials = "S3 credentials are not configured"

    def schema(self):
        return DriverSchema(
            _("S3 compatible"),
            _(
                "S3 tests write and delete a unique object under .stardrive-probes. Private HTTP/HTTPS endpoints are allowed; use only trusted destinations."
            ),
            (
                ConfigField("region", _("Region")),
                ConfigField(
                    "endpoint", _("Endpoint"), "url", validator=validate_endpoint
                ),
                ConfigField("bucket", _("Bucket")),
                ConfigField(
                    "access_key_id", _("AccessKey ID"), "password", sensitive=True
                ),
                ConfigField(
                    "access_key_secret",
                    _("AccessKey Secret"),
                    "password",
                    sensitive=True,
                ),
                ConfigField("prefix", _("Object prefix"), required=False),
            ),
        )

    def unavailable_reason(self):
        from . import backend

        if backend.boto3 is None:
            return "S3 support requires boto3"

    def decode(self, public, secrets):
        config = super().decode(public, secrets)
        validate_s3(config)
        return config

    def check_edit(self, active):
        if active:
            raise ValueError(
                "Switch to another profile before editing active S3 settings"
            )

    def check_activation(self, config, tested):
        super().check_activation(config, tested)
        if tested is not True:
            raise ValueError("Test the saved S3 profile successfully before activation")

    def build(self, config, user_id):
        from . import backend

        storage = backend.S3Storage(config, user_id)

        expected = urlsplit(config.endpoint)

        def check_destination(request, **kwargs):
            actual = urlsplit(request.url)
            if (actual.scheme, actual.hostname, actual.port) != (
                expected.scheme,
                expected.hostname,
                expected.port,
            ):
                raise ValueError("S3 destination changed; redirects are not allowed")

        storage.client.meta.events.register("before-send.s3", check_destination)
        return storage

    def connection_test(self, config):
        key = "/".join(
            filter(None, [config.prefix.strip("/"), ".stardrive-probes", uuid4().hex])
        )
        storage = self.build(config, "connection-test")
        payload = b"StarDrive connection probe"
        try:
            storage._call("put_object", Key=key, Body=payload, IfNoneMatch="*")
            body = storage._call("get_object", Key=key)["Body"]
            try:
                success = body.read(len(payload) + 1) == payload
            finally:
                body.close()
        except Exception:
            success = False
        finally:
            cleanup_failed = False
            try:
                storage._call("delete_object", Key=key)
            except Exception:
                cleanup_failed = True
            finally:
                storage.close()
        if cleanup_failed:
            return (
                False,
                "S3 probe cleanup failed; inspect .stardrive-probes before retrying",
            )
        return (
            (True, "Storage profile connection verified")
            if success
            else (
                False,
                "S3 probe failed; check endpoint, credentials and object permissions",
            )
        )
