from pii_gateway.masker import Masker


def test_phone_is_masked_and_restored() -> None:
    masker = Masker()
    result = masker.mask("我的手机号是 13812345678，有事打给我", "s1")
    assert "13812345678" not in result.text
    assert "[PHONE_1]" in result.text
    assert masker.restore("已收到 [PHONE_1]", "s1") == "已收到 13812345678"


def test_same_value_reuses_placeholder() -> None:
    masker = Masker()
    result = masker.mask("13812345678 和 13812345678", "s2")
    assert result.text == "[PHONE_1] 和 [PHONE_1]"
    assert result.count == 1


def test_different_values_get_incrementing_placeholders() -> None:
    masker = Masker()
    result = masker.mask("13812345678 和 13912345678", "s3")
    assert result.text == "[PHONE_1] 和 [PHONE_2]"
    assert result.count == 2


def test_id_card_bank_card_and_email() -> None:
    masker = Masker()
    text = "身份证 11010519491231002X，银行卡 6222020200112233445，邮箱 a.b@corp.cn"
    result = masker.mask(text, "s4")
    assert "11010519491231002X" not in result.text
    assert "6222020200112233445" not in result.text
    assert "a.b@corp.cn" not in result.text
    restored = masker.restore(result.text, "s4")
    assert restored == text


def test_whitelist_is_respected() -> None:
    masker = Masker(whitelist=["13812345678"])
    result = masker.mask("客服电话 13812345678", "s5")
    assert result.text == "客服电话 13812345678"
    assert result.count == 0


def test_plain_text_passes_through() -> None:
    masker = Masker()
    result = masker.mask("今天天气不错，适合写代码。", "s6")
    assert result.text == "今天天气不错，适合写代码。"
    assert result.count == 0


def test_clear_session_drops_mapping() -> None:
    masker = Masker()
    masker.mask("13812345678", "s7")
    masker.clear_session("s7")
    assert masker.restore("[PHONE_1]", "s7") == "[PHONE_1]"
