import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from pii_gateway.config import GatewayConfig, StorageConfig, UpstreamConfig
from pii_gateway.main import create_app
from pii_gateway.proxy import StreamRestorer


def _make_client(tmp_path: Path, handler) -> tuple[TestClient, GatewayConfig]:
    cfg = GatewayConfig(
        upstream=UpstreamConfig(base_url="https://upstream.test/v1"),
        storage=StorageConfig(audit_db=str(tmp_path / "audit.db")),
    )
    app = create_app(config=cfg, transport=httpx.MockTransport(handler))
    return TestClient(app), cfg


def _sse_body(events: list[str]) -> bytes:
    return "".join(f"data: {event}\n\n" for event in events).encode()


def _parse_sse(text: str) -> list:
    parsed: list = []
    for block in text.strip().split("\n\n"):
        data = "".join(
            line[5:].strip() for line in block.splitlines() if line.startswith("data:")
        )
        if not data:
            continue
        parsed.append("[DONE]" if data == "[DONE]" else json.loads(data))
    return parsed


def _completion(content: str) -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def test_non_stream_masks_request_and_restores_response(tmp_path: Path) -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_completion("已记录 [PHONE_1]，稍后联系。"))

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s1"},
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "我的手机号是 13812345678，帮我登记"}],
        },
    )
    assert response.status_code == 200
    assert seen["url"] == "https://upstream.test/v1/chat/completions"
    assert seen["body"]["messages"][0]["content"] == "我的手机号是 [PHONE_1]，帮我登记"
    assert response.json()["choices"][0]["message"]["content"] == "已记录 13812345678，稍后联系。"


def test_stream_restores_placeholder_split_across_chunks(tmp_path: Path) -> None:
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"role": "assistant"}}]}),
        json.dumps({"choices": [{"index": 0, "delta": {"content": "已记录 [PHO"}}]}),
        json.dumps({"choices": [{"index": 0, "delta": {"content": "NE_1]，请联"}}]}),
        json.dumps({"choices": [{"index": 0, "delta": {"content": "系 [PER"}}]}),
        json.dumps({"choices": [{"index": 0, "delta": {"content": "SON_1] 确认。"}}]}),
        json.dumps({"choices": [], "usage": {"prompt_tokens": 15, "completion_tokens": 9}}),
        "[DONE]",
    ]
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, content=_sse_body(events), headers={"content-type": "text/event-stream"}
        )

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s2"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "请转告张三，电话 13812345678"}],
        },
    )
    assert response.status_code == 200
    assert seen["body"]["messages"][0]["content"] == "请转告[PERSON_1]，电话 [PHONE_1]"
    payloads = _parse_sse(response.text)
    assert payloads[-1] == "[DONE]"
    text = "".join(
        item["choices"][0]["delta"].get("content", "")
        for item in payloads[:-1]
        if item.get("choices")
    )
    assert text == "已记录 13812345678，请联系 张三 确认。"
    assert "[PHONE_1]" not in response.text
    assert "[PERSON_1]" not in response.text


def test_stream_placeholder_completed_by_next_chunk(tmp_path: Path) -> None:
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"content": "电话 [PHONE_1"}}]}),
        json.dumps({"choices": [{"index": 0, "delta": {"content": "] 已记下"}}]}),
        "[DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse_body(events))

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s3"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "我的手机号 13812345678"}],
        },
    )
    payloads = _parse_sse(response.text)
    text = "".join(
        item["choices"][0]["delta"].get("content", "")
        for item in payloads[:-1]
        if item.get("choices")
    )
    assert text == "电话 13812345678 已记下"


def test_stream_flush_emits_buffered_tail(tmp_path: Path) -> None:
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"content": "见 [PHONE_"}}]}),
        "[DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse_body(events))

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s4"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "我的手机号 13812345678"}],
        },
    )
    payloads = _parse_sse(response.text)
    text = "".join(
        item["choices"][0]["delta"].get("content", "")
        for item in payloads[:-1]
        if item.get("choices")
    )
    assert text == "见 [PHONE_"
    assert payloads[-1] == "[DONE]"


def test_audit_log_has_counts_and_no_plaintext(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("已记录 [PHONE_1]"))

    client, cfg = _make_client(tmp_path, handler)
    client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s5"},
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "我的手机号是 13812345678"}],
        },
    )
    items = client.get("/v1/audit").json()["items"]
    assert len(items) == 1
    record = items[0]
    assert record["entity_types"] == {"phone_cn": 1}
    assert record["entity_count"] == 1
    assert record["model"] == "gpt-4o-mini"
    assert record["stream"] is False
    assert record["status"] == 200
    assert record["prompt_tokens"] == 12
    assert record["completion_tokens"] == 8
    assert record["latency_ms"] >= 0
    assert b"13812345678" not in Path(cfg.storage.audit_db).read_bytes()


def test_stream_request_is_audited(tmp_path: Path) -> None:
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"content": "收到"}}]}),
        json.dumps({"choices": [], "usage": {"prompt_tokens": 15, "completion_tokens": 9}}),
        "[DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse_body(events))

    client, _ = _make_client(tmp_path, handler)
    client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s6"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "请转告张三，电话 13812345678"}],
        },
    )
    record = client.get("/v1/audit").json()["items"][0]
    assert record["stream"] is True
    assert record["entity_types"] == {"phone_cn": 1, "person_name": 1}
    assert record["entity_count"] == 2
    assert record["prompt_tokens"] == 15
    assert record["completion_tokens"] == 9


def test_upstream_error_is_passed_through(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s7"},
        json={
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "电话 13812345678"}],
        },
    )
    assert response.status_code == 429
    assert response.json() == {"error": {"message": "rate limited"}}
    record = client.get("/v1/audit").json()["items"][0]
    assert record["status"] == 429


def test_stream_upstream_error_is_passed_through(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream boom")

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s8"},
        json={
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "电话 13812345678"}],
        },
    )
    assert response.status_code == 500
    assert "upstream boom" in response.text
    record = client.get("/v1/audit").json()["items"][0]
    assert record["status"] == 500


def test_multimodal_content_parts_are_masked(tmp_path: Path) -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_completion("已登记 [PHONE_1]"))

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"X-Session-Id": "s9"},
        json={
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "电话 13812345678"},
                        {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
                    ],
                }
            ],
        },
    )
    parts = seen["body"]["messages"][0]["content"]
    assert parts[0]["text"] == "电话 [PHONE_1]"
    assert parts[1] == {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}
    assert response.json()["choices"][0]["message"]["content"] == "已登记 13812345678"


def test_user_field_scopes_the_session(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("已记录 [PHONE_1]"))

    client, _ = _make_client(tmp_path, handler)
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "gpt-4o-mini",
            "user": "u-42",
            "messages": [{"role": "user", "content": "电话 13812345678"}],
        },
    )
    assert response.json()["choices"][0]["message"]["content"] == "已记录 13812345678"
    restored = client.post("/v1/restore", json={"text": "[PHONE_1]", "session_id": "u-42"})
    assert restored.json()["text"] == "13812345678"


def test_stream_restorer_buffers_partial_placeholder() -> None:
    restorer = StreamRestorer(lambda text: text.replace("[PHONE_1]", "13812345678"))
    assert restorer.feed("电话 [PHO") == "电话 "
    assert restorer.feed("NE_1] 好的") == "13812345678 好的"
    assert restorer.flush() == ""


def test_stream_restorer_flushes_unfinished_fragment() -> None:
    restorer = StreamRestorer(lambda text: text.replace("[PHONE_1]", "13812345678"))
    assert restorer.feed("见 [PHO") == "见 "
    assert restorer.flush() == "[PHO"
