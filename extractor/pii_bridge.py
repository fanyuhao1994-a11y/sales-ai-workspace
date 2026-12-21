import re
import requests

PII_API_URL = "http://localhost:3000/api/v1/sanitize-text"


def mask_sensitive_text(raw_text: str) -> tuple[str, dict]:
    """
    调用本地 pii-secure-app 对文本进行脱敏。
    返回: (脱敏后的安全文本, 还原密码本)
    """
    try:
        resp = requests.post(PII_API_URL, json={"text": raw_text}, timeout=3)
        if resp.status_code == 200:
            data = resp.json()
            print("      🛡️ 已通过 pii-secure-app 完成敏感信息脱敏")
            return data["sanitized_text"], data.get("mapping", {})
    except Exception:
        print("      ⚠️ 未检测到运行中的 pii-secure-app，启用本地应急脱敏规则")

    # 应急备用规则（防止你忘了开 Node 服务时信息裸奔）
    mapping = {}
    counter = 1

    def _sub_phone(m):
        nonlocal counter
        token = f"[PHONE_{counter}]"
        counter += 1
        mapping[token] = m.group(0)
        return token

    clean = re.sub(r"1[3-9]\d{9}", _sub_phone, raw_text)
    return clean, mapping


def restore_sensitive_data(row_dict: dict, mapping: dict) -> dict:
    """
    AI 提取完之后，在本地把 [PHONE_1] 等占位符还原成真实信息，方便销售跟进。
    """
    if not mapping:
        return row_dict

    restored = {}
    for col, val in row_dict.items():
        if isinstance(val, str):
            for token, real_val in mapping.items():
                val = val.replace(token, real_val)
        restored[col] = val
    return restored