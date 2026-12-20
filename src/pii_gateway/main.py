"""FastAPI application for pii-gateway."""

from __future__ import annotations

import os

from fastapi import FastAPI
from pydantic import BaseModel, Field

from . import __version__
from .config import GatewayConfig, load_config
from .masker import Masker


class MaskRequest(BaseModel):
    text: str = Field(..., description="Text to mask before sending to an LLM")
    session_id: str = Field("default", description="Conversation scope for placeholder mappings")


class RestoreRequest(BaseModel):
    text: str = Field(..., description="Model output that may contain placeholders")
    session_id: str = Field("default", description="Conversation scope for placeholder mappings")


def create_app(config: GatewayConfig | None = None) -> FastAPI:
    """Build the FastAPI app. Tests pass an explicit config; production loads YAML."""
    cfg = config or load_config(os.environ.get("PII_GATEWAY_CONFIG"))
    masker = Masker(
        rules=cfg.masking.rules,
        whitelist=cfg.masking.whitelist,
        custom_patterns=cfg.masking.custom_patterns,
        ttl_seconds=cfg.session.ttl_seconds,
    )

    app = FastAPI(
        title="pii-gateway",
        version=__version__,
        description="Mask PII before LLM requests, restore it in responses.",
    )
    app.state.config = cfg
    app.state.masker = masker

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post("/v1/mask")
    def mask(request: MaskRequest) -> dict[str, object]:
        result = masker.mask(request.text, request.session_id)
        return {"text": result.text, "entities": result.entities}

    @app.post("/v1/restore")
    def restore(request: RestoreRequest) -> dict[str, str]:
        return {"text": masker.restore(request.text, request.session_id)}

    return app


app = create_app()
