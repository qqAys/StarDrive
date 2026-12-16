from dataclasses import dataclass, field


DRIVER_ID = "AliyunOSS"


@dataclass(slots=True, frozen=True)
class OSSConfig:
    region: str
    endpoint: str
    bucket: str
    access_key_id: str
    access_key_secret: str = field(repr=False)
    prefix: str = ""
