from app.core.i18n import _
from app.storage.provider import ConfigField, DriverSchema, StorageProvider
from .config import DRIVER_ID, OSSConfig


class AliyunOSSProvider(StorageProvider[OSSConfig]):
    id = DRIVER_ID
    model = OSSConfig
    missing_credentials = "OSS is not configured"

    def schema(self):
        return DriverSchema(
            _("Aliyun OSS"),
            _("Testing reads bucket information. Use a trusted endpoint."),
            (
                ConfigField("region", _("Region")),
                ConfigField("endpoint", _("Endpoint")),
                ConfigField("bucket", _("Bucket")),
                ConfigField("access_key_id", _("AccessKey ID"), masked=True),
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

        if backend.oss is None:
            return "Aliyun OSS support requires the 'alibabacloud-oss-v2' package"

    def build(self, config, user_id):
        from . import backend

        return backend.AliyunOSSStorage(config, user_id)

    def connection_test(self, config):
        if reason := self.unavailable_reason():
            return False, reason
        from .backend import create_client, oss

        try:
            client = create_client(config)
            client.get_bucket_info(oss.GetBucketInfoRequest(bucket=config.bucket))
        except Exception:
            return (
                False,
                "OSS connection failed; check endpoint, credentials and bucket permissions",
            )
        return True, "Storage profile connection verified"
