"""PII 脱敏/还原单元测试：简历文本发 LLM 前的隐私最小化。"""

import json

from app.core.pii import extract_contacts, mask_pii, restore_pii, restore_pii_in_json


def test_mask_and_restore_roundtrip():
    text = "联系人张三，手机 13812345678，邮箱 zhangsan@example.com，身份证 110101199003077758。"
    masked, mapping = mask_pii(text)
    # 真实值不出现在脱敏文本中，占位符出现
    assert "13812345678" not in masked
    assert "zhangsan@example.com" not in masked
    assert "110101199003077758" not in masked
    assert "[PHONE_" in masked and "[EMAIL_" in masked and "[ID_" in masked
    # 还原后与原文一致
    assert restore_pii(masked, mapping) == text


def test_same_value_reuses_same_placeholder():
    text = "电话 13812345678；备用电话 13812345678"
    masked, mapping = mask_pii(text)
    assert masked.count("[PHONE_1]") == 2
    assert len(mapping) == 1
    assert restore_pii(masked, mapping) == text


def test_different_values_get_indexed_placeholders():
    text = "手机 13812345678，座机 010-88886666，邮箱 a@b.com，邮箱 b@c.cn"
    masked, mapping = mask_pii(text)
    assert mapping["[PHONE_1]"] == "13812345678"
    assert mapping["[PHONE_2]"] == "010-88886666"
    assert mapping["[EMAIL_1]"] == "a@b.com"
    assert mapping["[EMAIL_2]"] == "b@c.cn"
    assert restore_pii(masked, mapping) == text


def test_dates_and_ids_not_masked():
    """日期、工号类数字串不应被误替换。"""
    text = "2026-12-05 入职，工号 20260123，部门电话见官网。"
    masked, mapping = mask_pii(text)
    assert masked == text
    assert mapping == {}


def test_email_masked_before_mobile_pattern():
    """邮箱本地部分含手机号样式数字串时，必须整体按邮箱处理。"""
    text = "邮箱 13812345678@163.com"
    masked, mapping = mask_pii(text)
    assert masked == "邮箱 [EMAIL_1]"
    assert mapping == {"[EMAIL_1]": "13812345678@163.com"}


def test_restore_pii_in_json_recursive():
    text = "手机 13900001111，邮箱 x@y.com"
    masked, mapping = mask_pii(text)
    payload = {
        "basic": {"phone": "[PHONE_1]", "email": "[EMAIL_1]", "name": "李四"},
        "advantages": [{"point": "5 年经验", "evidence": "联系电话 [PHONE_1]"}],
        "suggestions": [{"name": "Python", "suggestion": "满足", "evidence": "邮箱 [EMAIL_1] 可联系"}],
        "score": 88.5,
        "nested": {"list": ["[PHONE_1]", 1, None]},
    }
    restored = json.loads(restore_pii_in_json(json.dumps(payload, ensure_ascii=False), mapping))
    assert restored["basic"]["phone"] == "13900001111"
    assert restored["basic"]["email"] == "x@y.com"
    assert restored["advantages"][0]["evidence"] == "联系电话 13900001111"
    assert restored["suggestions"][0]["evidence"] == "邮箱 x@y.com 可联系"
    assert restored["nested"]["list"][0] == "13900001111"
    assert restored["nested"]["list"][1] == 1


def test_restore_without_mapping_is_noop():
    assert restore_pii_in_json('{"a": "b"}', {}) == '{"a": "b"}'
    assert restore_pii("无占位符", {}) == "无占位符"


def test_extract_contacts_basic():
    text = "联系人张三，手机 13812345678，邮箱 zhangsan@example.com"
    assert extract_contacts(text) == {"phone": "13812345678", "email": "zhangsan@example.com"}


def test_extract_contacts_separated_formats():
    """简历常见分组写法：短横线 / 空格分隔的 3-4-4。"""
    assert extract_contacts("电话：188-5163-9274")["phone"] == "188-5163-9274"
    assert extract_contacts("电话：138 1234 5678")["phone"] == "138 1234 5678"
    assert extract_contacts("电话：+86 138-1234-5678")["phone"] == "+86 138-1234-5678"


def test_extract_contacts_prefers_mobile_over_landline():
    text = "座机 010-88886666，手机 13900001111"
    assert extract_contacts(text)["phone"] == "13900001111"


def test_extract_contacts_landline_only():
    assert extract_contacts("座机 010-88886666")["phone"] == "010-88886666"


def test_extract_contacts_missing():
    assert extract_contacts("纯文本简历，没有任何联系方式") == {"phone": None, "email": None}
