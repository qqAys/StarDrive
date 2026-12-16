"""Application composition root. Registration order also sets the new-profile default."""

from app.storage.drivers.aliyun_oss.provider import AliyunOSSProvider
from app.storage.drivers.local.provider import LocalProvider
from app.storage.drivers.s3.provider import S3Provider
from app.storage.registry import StorageRegistry

registry = StorageRegistry()
default_provider = LocalProvider()
registry.register(AliyunOSSProvider())
registry.register(default_provider)
registry.register(S3Provider())
