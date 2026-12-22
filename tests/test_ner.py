from pii_gateway.masker import Masker


def test_person_name_is_masked() -> None:
    masker = Masker()
    result = masker.mask("请联系张三确认", "n1")
    assert result.text == "请联系[PERSON_1]确认"
    assert result.entities == [{"type": "person_name", "placeholder": "[PERSON_1]"}]


def test_multiple_people_get_distinct_placeholders() -> None:
    masker = Masker()
    result = masker.mask("王小明和王小红，抄送刘德华。", "n2")
    assert result.text == "[PERSON_1]和[PERSON_2]，抄送[PERSON_3]。"
    assert result.count == 3


def test_same_person_reuses_placeholder() -> None:
    masker = Masker()
    result = masker.mask("张三和张三", "n3")
    assert result.text == "[PERSON_1]和[PERSON_1]"
    assert result.count == 1


def test_organization_is_masked() -> None:
    masker = Masker()
    result = masker.mask("我在清华大学读书", "n4")
    assert result.text == "我在[ORG_1]读书"
    assert result.entities == [{"type": "organization", "placeholder": "[ORG_1]"}]


def test_locations_are_masked() -> None:
    masker = Masker()
    result = masker.mask("我们在北京和上海都有客户", "n5")
    assert result.text == "我们在[LOCATION_1]和[LOCATION_2]都有客户"
    assert result.count == 2


def test_plain_sentences_have_no_ner_matches() -> None:
    masker = Masker()
    for text in ("今天天气不错，适合写代码。", "用 Python 写一个 FastAPI 服务"):
        result = masker.mask(text, "n6")
        assert result.text == text
        assert result.count == 0


def test_ner_whitelist_is_respected() -> None:
    masker = Masker(whitelist=["张三"])
    result = masker.mask("请联系张三确认", "n7")
    assert result.text == "请联系张三确认"
    assert result.count == 0


def test_ner_can_be_disabled() -> None:
    masker = Masker(rules=["phone_cn"])
    result = masker.mask("请联系张三确认", "n8")
    assert result.text == "请联系张三确认"
    assert result.count == 0


def test_ner_combines_with_regex_rules_and_restores() -> None:
    masker = Masker()
    original = "请转告张三，电话13812345678，邮箱 zhangsan@example.com"
    result = masker.mask(original, "n9")
    assert result.text == "请转告[PERSON_1]，电话[PHONE_1]，邮箱 [EMAIL_1]"
    assert masker.restore(result.text, "n9") == original


def test_ner_stopwords_are_not_masked() -> None:
    masker = Masker()
    result = masker.mask("他的银行卡和支付宝都绑定了，谢谢", "n11")
    assert "银行卡" in result.text
    assert "支付宝" in result.text
    assert "谢谢" in result.text
    assert result.count == 0


def test_ner_does_not_touch_existing_placeholders() -> None:
    masker = Masker()
    text = "已收到 [PHONE_1]，请联系 [PERSON_1] 确认。"
    result = masker.mask(text, "n10")
    assert result.text == text
    assert result.count == 0
