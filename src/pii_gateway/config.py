"""Configuration models and YAML loader."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class UpstreamConfig(BaseModel):
    """Settings for the OpenAI-compatible upstream endpoint."""

    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "UPSTREAM_API_KEY"
    timeout_seconds: float = 60.0


class MaskingConfig(BaseModel):
    """Which rules to apply and what to leave untouched."""

    rules: list[str] = Field(
        default_factory=lambda: [
            "phone_cn",
            "email",
            "id_card_cn",
            "bank_card",
            "license_plate",
            "person_name",
            "organization",
            "location",
        ]
    )
    whitelist: list[str] = Field(default_factory=list)
    custom_patterns: list[dict[str, str]] = Field(default_factory=list)


class SessionConfig(BaseModel):
    """Lifetime of placeholder -> original mappings."""

    ttl_seconds: int = 1800


class StorageConfig(BaseModel):
    """Where runtime data such as audit logs is stored."""

    audit_db: str = "data/audit.db"


class GatewayConfig(BaseModel):
    """Top-level gateway configuration."""

    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    masking: MaskingConfig = Field(default_factory=MaskingConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)


def load_config(path: str | Path | None = None) -> GatewayConfig:
    """Load configuration from a YAML file, or return defaults when path is None."""
    if path is None:
        return GatewayConfig()
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"config file not found: {config_path}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    return GatewayConfig.model_validate(raw)
