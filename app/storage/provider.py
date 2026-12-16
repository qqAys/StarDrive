"""Driver metadata and typed configuration. No database, UI or SDK imports."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from app.storage.base import StorageBackend

Value = str | int | bool | None


@dataclass(slots=True)
class StorageProfileDraft:
    name: str
    backend_type: str
    public_config: dict
    secrets: dict | None = field(default=None, repr=False)
    profile_id: str | None = None


@dataclass(frozen=True)
class ConfigField:
    name: str
    label: str
    kind: Literal["string", "password", "integer", "boolean", "enum", "url"] = "string"
    default: Value = ""
    required: bool = True
    sensitive: bool = False
    readonly: bool = False
    masked: bool = False
    hint: str = ""
    choices: tuple[str, ...] = ()
    visible_if: tuple[str, Value] | None = None
    validator: Callable[[Value], None] | None = None

    def __post_init__(self):
        if self.kind == "password":
            object.__setattr__(self, "sensitive", True)

    def visible(self, values: dict) -> bool:
        return (
            not self.visible_if or values.get(self.visible_if[0]) == self.visible_if[1]
        )

    def parse(self, value: Value) -> Value:
        if isinstance(value, str):
            value = value.strip()
        if value in (None, ""):
            # Incomplete credentials can be saved, never probed or activated.
            if self.required and not self.sensitive:
                raise ValueError(f"{self.label} is required")
            return self.default
        if self.kind == "integer":
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            if type(value) is not int:
                raise ValueError(f"Invalid {self.label}")
        elif self.kind == "boolean":
            if type(value) is not bool:
                raise ValueError(f"Invalid {self.label}")
        elif not isinstance(value, str) or (
            self.kind == "enum" and value not in self.choices
        ):
            raise ValueError(f"Invalid {self.label}")
        if self.validator:
            self.validator(value)
        if self.kind == "url":
            try:
                parsed = urlsplit(value)
                parsed.port
                valid = (
                    parsed.scheme in {"https", "http"}
                    and parsed.hostname
                    and parsed.username is None
                    and not any(c.isspace() for c in value)
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError(f"Invalid {self.label}")
        return value


@dataclass(frozen=True)
class DriverSchema:
    label: str
    description: str
    fields: tuple[ConfigField, ...]


class StorageProvider[Config](ABC):
    """Stateless factory. Methods are synchronous. Probes run in a worker."""

    id: str
    model: type[Config]
    missing_credentials = "Storage secret is not configured"

    @abstractmethod
    def schema(self) -> DriverSchema:
        """Resolve labels in the current user's language on each call."""

    def unavailable_reason(self) -> str | None:
        return None

    @property
    def public_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.schema().fields if not f.sensitive)

    @property
    def secret_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.schema().fields if f.sensitive)

    def decode(self, public: dict, secrets: dict) -> Config:
        values = {}
        for spec in self.schema().fields:
            source = secrets if spec.sensitive else public
            if spec.readonly or not spec.visible(values):
                values[spec.name] = spec.default
            else:
                values[spec.name] = spec.parse(source.get(spec.name, spec.default))
        return self.model(**values)

    def validate(self, draft: StorageProfileDraft) -> Config:
        if not draft.name.strip():
            raise ValueError("Profile name is required")
        if draft.backend_type != self.id:
            raise ValueError("Unsupported storage backend")
        return self.decode(draft.public_config, draft.secrets or {})

    def public_config(self, config: Config) -> dict:
        return {key: getattr(config, key) for key in self.public_fields}

    def check_ready(self, config: Config) -> None:
        public = self.public_config(config)
        for spec in self.schema().fields:
            if (
                spec.sensitive
                and spec.required
                and spec.visible(public)
                and not getattr(config, spec.name)
            ):
                raise ValueError(self.missing_credentials)

    def check_activation(self, config: Config, tested: bool | None) -> None:
        self.check_ready(config)

    def check_edit(self, active: bool) -> None:
        """Reject edits that require switching away from the active profile."""

    @abstractmethod
    def build(self, config: Config, user_id: str) -> StorageBackend:
        """Return an independent instance confined to this user's root."""

    @abstractmethod
    def connection_test(self, config: Config) -> tuple[bool, str]:
        """Close all probe resources. Return only credential-free status text."""
