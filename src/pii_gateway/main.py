"""FastAPI application for pii-gateway."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__
from .audit import AuditLogger
from .config import GatewayConfig, load_config
from .masker import Masker
from .proxy import StreamRestorer


class MaskRequest(BaseModel):
    text: str = Field(..., description="Text to mask before sending to an LLM")
    session_id: str = Field("default", description="Conversation scope for placeholder mappings")


class RestoreRequest(BaseModel):
    text: str = Field(..., description="Model output that may contain placeholders")
    session_id: str = Field("default", description="Conversation scope for placeholder mappings")


def _sse(payload: Any) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(
    config: GatewayConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the FastAPI app. Tests pass an explicit config and mock transport."""
    cfg = config or load_config(os.environ.get("PII_GATEWAY_CONFIG"))
    masker = Masker(
        rules=cfg.masking.rules,
        whitelist=cfg.masking.whitelist,
        custom_patterns=cfg.masking.custom_patterns,
        ttl_seconds=cfg.session.ttl_seconds,
    )
    audit = AuditLogger(cfg.storage.audit_db)

    app = FastAPI(
        title="pii-gateway",
        version=__version__,
        description="Mask PII before LLM requests, restore it in responses.",
    )
    app.state.config = cfg
    app.state.masker = masker
    app.state.audit = audit

    def _session_id(request: Request, body: dict[str, Any]) -> str:
        return request.headers.get("X-Session-Id") or str(body.get("user") or "default")

    def _mask_body(body: dict[str, Any], session_id: str) -> Counter[str]:
        counts: Counter[str] = Counter()
        for message in body.get("messages") or []:
            content = message.get("content")
            if isinstance(content, str):
                result = masker.mask(content, session_id)
                message["content"] = result.text
                for entity in result.entities:
                    counts[entity["type"]] += 1
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        result = masker.mask(part["text"], session_id)
                        part["text"] = result.text
                        for entity in result.entities:
                            counts[entity["type"]] += 1
        return counts

    async def _stream_completion(
        upstream: httpx.Response,
        client: httpx.AsyncClient,
        session_id: str,
        request_id: str,
        model: str | None,
        counts: Counter[str],
        started: float,
    ):
        content_restorer = StreamRestorer(lambda text: masker.restore(text, session_id))
        reasoning_restorer = StreamRestorer(lambda text: masker.restore(text, session_id))
        usage: dict[str, Any] = {}
        status = upstream.status_code
        try:
            async for line in upstream.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    tail = content_restorer.flush()
                    if tail:
                        yield _sse(
                            {
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": tail},
                                        "finish_reason": None,
                                    }
                                ]
                            }
                        )
                    yield "data: [DONE]\n\n"
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    yield f"data: {payload}\n\n"
                    continue
                if isinstance(chunk, dict):
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            delta["content"] = content_restorer.feed(content)
                        reasoning = delta.get("reasoning_content")
                        if isinstance(reasoning, str) and reasoning:
                            delta["reasoning_content"] = reasoning_restorer.feed(reasoning)
                yield _sse(chunk)
        finally:
            await upstream.aclose()
            await client.aclose()
            audit.record(
                request_id=request_id,
                session_id=session_id,
                model=model,
                stream=True,
                status=status,
                entity_types=dict(counts),
                latency_ms=(time.perf_counter() - started) * 1000,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
            )

    static_dir = Path(__file__).parent / "static"

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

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

    @app.get("/v1/audit")
    def audit_items(limit: int = 20) -> dict[str, object]:
        return {"items": audit.recent(limit=limit)}

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        body = await request.json()
        request_id = uuid.uuid4().hex
        session_id = _session_id(request, body)
        counts = _mask_body(body, session_id)
        model = body.get("model")
        stream = bool(body.get("stream"))
        url = cfg.upstream.base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        api_key = os.environ.get(cfg.upstream.api_key_env, "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        started = time.perf_counter()

        if stream:
            client = httpx.AsyncClient(transport=transport, timeout=cfg.upstream.timeout_seconds)
            try:
                upstream = await client.send(
                    client.build_request("POST", url, json=body, headers=headers), stream=True
                )
            except Exception:
                await client.aclose()
                raise
            if upstream.status_code >= 400:
                raw = await upstream.aread()
                content_type = upstream.headers.get("content-type", "application/json")
                await upstream.aclose()
                await client.aclose()
                audit.record(
                    request_id=request_id,
                    session_id=session_id,
                    model=model,
                    stream=True,
                    status=upstream.status_code,
                    entity_types=dict(counts),
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
                return Response(
                    content=raw, status_code=upstream.status_code, media_type=content_type
                )
            return StreamingResponse(
                _stream_completion(
                    upstream, client, session_id, request_id, model, counts, started
                ),
                media_type="text/event-stream",
            )

        async with httpx.AsyncClient(
            transport=transport, timeout=cfg.upstream.timeout_seconds
        ) as client:
            upstream = await client.post(url, json=body, headers=headers)
        latency_ms = (time.perf_counter() - started) * 1000
        try:
            payload = upstream.json()
        except ValueError:
            payload = {"error": upstream.text}
        usage = payload.get("usage") if isinstance(payload, dict) else None
        if upstream.status_code < 400 and isinstance(payload, dict):
            for choice in payload.get("choices") or []:
                message = choice.get("message") or {}
                for key in ("content", "reasoning_content"):
                    if isinstance(message.get(key), str):
                        message[key] = masker.restore(message[key], session_id)
        audit.record(
            request_id=request_id,
            session_id=session_id,
            model=model,
            stream=False,
            status=upstream.status_code,
            entity_types=dict(counts),
            latency_ms=latency_ms,
            prompt_tokens=usage.get("prompt_tokens") if isinstance(usage, dict) else None,
            completion_tokens=usage.get("completion_tokens") if isinstance(usage, dict) else None,
        )
        return JSONResponse(payload, status_code=upstream.status_code)

    return app


app = create_app()
