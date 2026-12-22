from fastapi.testclient import TestClient

from pii_gateway.main import create_app


def test_healthz() -> None:
    client = TestClient(create_app())
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_demo_page_is_served() -> None:
    client = TestClient(create_app())
    response = client.get("/")
    assert response.status_code == 200
    assert "pii-gateway" in response.text


def test_mask_and_restore_roundtrip() -> None:
    client = TestClient(create_app())
    original = "请联系张三，手机 13812345678，邮箱 zhangsan@example.com"
    masked = client.post("/v1/mask", json={"text": original, "session_id": "t1"}).json()
    assert "13812345678" not in masked["text"]
    assert "zhangsan@example.com" not in masked["text"]
    assert "[PHONE_1]" in masked["text"]

    reply = "已记录：[PHONE_1] 和 [EMAIL_1]"
    restored = client.post("/v1/restore", json={"text": reply, "session_id": "t1"}).json()
    assert "13812345678" in restored["text"]
    assert "zhangsan@example.com" in restored["text"]


def test_sessions_are_isolated() -> None:
    client = TestClient(create_app())
    client.post("/v1/mask", json={"text": "13812345678", "session_id": "a"})
    restored = client.post("/v1/restore", json={"text": "[PHONE_1]", "session_id": "b"}).json()
    assert restored["text"] == "[PHONE_1]"


def test_mask_reports_person_entity() -> None:
    client = TestClient(create_app())
    payload = client.post(
        "/v1/mask", json={"text": "请联系张三，手机 13812345678", "session_id": "t2"}
    ).json()
    assert payload["text"] == "请联系[PERSON_1]，手机 [PHONE_1]"
    types = {entity["type"] for entity in payload["entities"]}
    assert types == {"person_name", "phone_cn"}

    restored = client.post(
        "/v1/restore", json={"text": "已通知 [PERSON_1]", "session_id": "t2"}
    ).json()
    assert restored["text"] == "已通知 张三"
