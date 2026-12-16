import re
from urllib.parse import urlsplit
from dataclasses import dataclass, field


DRIVER_ID = "S3"


@dataclass(frozen=True)
class S3Config:
    endpoint: str
    region: str
    bucket: str
    access_key_id: str = field(repr=False)
    access_key_secret: str = field(repr=False)
    prefix: str = ""


def validate_endpoint(value: str) -> None:
    try:
        endpoint = urlsplit(value)
        endpoint.port  # Validate numeric port syntax.
        valid = (
            endpoint.scheme in {"http", "https"}
            and endpoint.hostname
            and endpoint.username is None
            and endpoint.password is None
            and not endpoint.query
            and not endpoint.fragment
            and endpoint.path in {"", "/"}
            and not any(c.isspace() for c in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Invalid S3 endpoint")


def validate_s3(config: S3Config):
    validate_endpoint(config.endpoint)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}", config.bucket):
        raise ValueError("Invalid S3 bucket")
    if "\\" in config.prefix or any(p in {".", ".."} for p in config.prefix.split("/")):
        raise ValueError("Invalid S3 prefix")
    if not config.region:
        raise ValueError("S3 region is required")
