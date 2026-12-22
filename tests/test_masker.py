from pii_gateway.masker import Masker

VALID_ID = "11010519491231002X"
INVALID_ID = "110105194912310021"
VALID_BANK_CARD = "6222020200112233446"  # 19 digits, valid Luhn
INVALID_BANK_CARD = "6222020200112233445"  # fails Luhn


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
    text = f"身份证 {VALID_ID}，银行卡 {VALID_BANK_CARD}，邮箱 a.b@corp.cn"
    result = masker.mask(text, "s4")
    assert VALID_ID not in result.text
    assert VALID_BANK_CARD not in result.text
    assert "a.b@corp.cn" not in result.text
    assert "[ID_CARD_1]" in result.text
    assert "[BANK_CARD_1]" in result.text
    assert "[EMAIL_1]" in result.text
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


def test_invalid_phone_length_is_not_masked() -> None:
    masker = Masker()
    text = "1381234567 和 138123456789"
    result = masker.mask(text, "s8")
    assert result.text == text
    assert result.count == 0


def test_id_card_with_bad_checksum_is_not_masked() -> None:
    masker = Masker()
    text = f"编号 {INVALID_ID}"
    result = masker.mask(text, "s9")
    assert result.text == text
    assert result.count == 0


def test_id_card_lowercase_x_is_masked() -> None:
    masker = Masker()
    text = "身份证 11010519491231002x"
    result = masker.mask(text, "s10")
    assert result.text == "身份证 [ID_CARD_1]"
    assert masker.restore(result.text, "s10") == text


def test_bank_card_with_bad_luhn_is_not_masked() -> None:
    masker = Masker()
    text = f"卡号 {INVALID_BANK_CARD}"
    result = masker.mask(text, "s11")
    assert result.text == text
    assert result.count == 0


def test_sixteen_digit_bank_card_is_masked() -> None:
    masker = Masker()
    result = masker.mask("卡号 6222021234567894", "s12")
    assert result.text == "卡号 [BANK_CARD_1]"


def test_email_without_tld_is_not_masked() -> None:
    masker = Masker()
    text = "联系 a@b 即可"
    result = masker.mask(text, "s13")
    assert result.text == text
    assert result.count == 0


def test_email_adjacent_to_chinese_is_fully_masked() -> None:
    masker = Masker()
    text = "如需对账，请将账单发送至lina.dev87@example.com。"
    result = masker.mask(text, "s22")
    assert result.text == "如需对账，请将账单发送至[EMAIL_1]。"
    assert masker.restore(result.text, "s22") == text


def test_email_followed_by_chinese_is_masked() -> None:
    masker = Masker()
    text = "请把简历发到liuyang.work@qq.com，注明应聘岗位。"
    result = masker.mask(text, "s23")
    assert result.text == "请把简历发到[EMAIL_1]，注明应聘岗位。"


def test_phone_inside_model_number_is_not_masked() -> None:
    masker = Masker()
    text = "产品型号 A13812345678B，已停产。"
    result = masker.mask(text, "s24")
    assert result.text == text
    assert result.count == 0


def test_license_plate_is_masked_and_restored() -> None:
    masker = Masker()
    text = "车牌京A12345请查"
    result = masker.mask(text, "s14")
    assert result.text == "车牌[PLATE_1]请查"
    assert masker.restore(result.text, "s14") == text


def test_new_energy_license_plate_is_masked() -> None:
    masker = Masker()
    result = masker.mask("新能源车 沪AD12345", "s15")
    assert result.text == "新能源车 [PLATE_1]"


def test_invalid_license_plate_is_not_masked() -> None:
    masker = Masker()
    text = "京A1234 和 AB12345"
    result = masker.mask(text, "s16")
    assert result.text == text
    assert result.count == 0


def test_entities_report_rule_types() -> None:
    masker = Masker()
    text = (
        f"电话13812345678，身份证{VALID_ID}，卡号{VALID_BANK_CARD}，"
        "邮箱 a@corp.cn，车牌京A12345"
    )
    result = masker.mask(text, "s17")
    types = {entity["type"] for entity in result.entities}
    assert types == {"phone_cn", "id_card_cn", "bank_card", "email", "license_plate"}
    assert masker.restore(result.text, "s17") == text


def test_custom_pattern_is_masked() -> None:
    masker = Masker(custom_patterns=[{"name": "order_no", "pattern": r"ORD-\d{8}"}])
    result = masker.mask("订单 ORD-20261220 已发货", "s18")
    assert result.text == "订单 [ORDER_NO_1] 已发货"
    assert masker.restore(result.text, "s18") == "订单 ORD-20261220 已发货"


def test_sessions_are_isolated() -> None:
    masker = Masker()
    masker.mask("13812345678", "a")
    assert masker.restore("[PHONE_1]", "b") == "[PHONE_1]"


def test_expired_session_mapping_is_evicted() -> None:
    masker = Masker(ttl_seconds=60)
    masker.mask("13812345678", "s20")
    masker._touched["s20"] -= 3600
    assert masker.restore("[PHONE_1]", "s20") == "[PHONE_1]"


def test_rules_can_be_disabled() -> None:
    masker = Masker(rules=["phone_cn"])
    result = masker.mask(f"身份证{VALID_ID}，电话13812345678", "s21")
    assert VALID_ID in result.text
    assert "[PHONE_1]" in result.text
