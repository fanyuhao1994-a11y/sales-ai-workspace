import os
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
import pandas as pd
from openai import AuthenticationError, BadRequestError, OpenAI
from pydantic import BaseModel, Field


def load_env_file():
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

load_env_file()


def _format_usage(usage) -> str:
    if usage is None:
        return ""
    p_det = getattr(usage, "prompt_tokens_details", None)
    c_det = getattr(usage, "completion_tokens_details", None)
    in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    cached = int(getattr(p_det, "cached_tokens", 0) or 0)
    rsn = int(getattr(c_det, "reasoning_tokens", 0) or 0)
    return f"in={in_tok} out={out_tok} cached={cached} rsn={rsn}"


class FollowUpPlan(BaseModel):
    priority_level: str = Field(
        description="跟进优先级建议，例如：P0-立刻处理（今天内）、P1-本周重点跟进、P2-常规培育"
    )
    missing_info_to_ask: str = Field(
        description="为了顺利报价或安排样品，还需要向客户确认哪些缺失信息（例如：具体型号图纸、收货地址、目标价位等）"
    )
    reply_draft: str = Field(
        description="可直接复制发送的跟进回复草稿（微信或邮件风格，语气专业热情；如果是海外客户，请用专业商务英语撰写，国内客户用中文）"
    )


def get_latest_extracted_file(extracted_dir: Path) -> Optional[Path]:
    excel_files = [
        p for p in extracted_dir.glob("leads_summary_*.xlsx")
        if not p.name.startswith("~$")
    ]
    if not excel_files:
        return None
    return max(excel_files, key=lambda p: p.stat().st_mtime)


def main():
    extracted_dir = Path("data/02_extracted")
    output_dir = Path("data/03_sales_outputs")

    latest_file = get_latest_extracted_file(extracted_dir)
    if not latest_file:
        print("❌ 在 data/02_extracted 里没找到线索汇总表，请先运行提取脚本！")
        return

    print(f"📂 正在读取最新线索表: {latest_file.name}")
    df = pd.read_excel(latest_file)

    if df.empty:
        print("⚠️ 线索表是空的，没有需要生成话术的客户。")
        return

    if "是否加急" in df.columns:
        df["_sort_key"] = df["是否加急"].apply(lambda x: 0 if str(x).strip() == "加急" else 1)
        df = df.sort_values(by="_sort_key").drop(columns=["_sort_key"]).reset_index(drop=True)

    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("未检测到 OPENAI_API_KEY，请先在根目录 .env 中配置。")

    model = os.getenv("OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna"
    reasoning_effort = os.getenv("OPENAI_REASONING_EFFORT", "none").strip() or "none"
    system_prompt = (
        "你是一名务实的精密配件技术销售。回复草稿要自然、真诚、简练，"
        "像平时在微信上跟客户沟通一样，严禁使用‘绿色通道’、‘高度重视’、‘闪电发货’等浮夸套话，"
        "重点把需要确认的技术参数和交期说清楚。"
    )

    client = OpenAI(max_retries=0)
    action_rows = []
    print(f"🤖 销售助手已就位（模型 {model}，reasoning_effort={reasoning_effort}），共 {len(df)} 位客户（加急客户已自动置顶），开始生成跟进方案...")

    for idx, row in df.iterrows():
        client_name = row.get("客户/发件人", "未知客户")
        print(f"   [{idx + 1}/{len(df)}] 正在为【{client_name}】起草跟进策略与话术...")

        lead_summary = (
            f"客户/发件人：{client_name}\n"
            f"联系方式：{row.get('联系方式', '未提供')}\n"
            f"是否加急：{row.get('是否加急', '常规')}\n"
            f"核心需求：{row.get('核心需求', '')}\n"
            f"交期/时间节点：{row.get('交期/时间节点', '未明确')}\n"
            f"数量/预算：{row.get('数量/预算', '未明确')}"
        )

        kwargs = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"请为以下客户制定跟进方案和可直接发送的回复话术：\n\n{lead_summary}"},
            ],
            "response_format": FollowUpPlan,
        }
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort
        if reasoning_effort == "none":
            kwargs["temperature"] = 0.3

        for attempt in range(1, 4):
            try:
                resp = client.chat.completions.parse(**kwargs)
                usage_str = _format_usage(getattr(resp, "usage", None))
                if usage_str:
                    print(f"      📊 token 用量：{usage_str}")
                msg = resp.choices[0].message
                if getattr(msg, "refusal", None):
                    raise RuntimeError(f"模型拒绝输出：{msg.refusal}")
                plan = msg.parsed
                if plan is None:
                    raise RuntimeError("模型未返回可解析的结构化结果")
                action_rows.append({
                    "优先级": plan.priority_level,
                    "是否加急": row.get("是否加急", ""),
                    "客户/发件人": client_name,
                    "联系方式": row.get("联系方式", ""),
                    "核心需求": row.get("核心需求", ""),
                    "交期/时间节点": row.get("交期/时间节点", ""),
                    "需向客户确认的细节": plan.missing_info_to_ask,
                    "可直接发送的回复草稿": plan.reply_draft,
                })
                break
            except (AuthenticationError, BadRequestError) as e:
                action_rows.append({"客户/发件人": client_name, "错误信息": str(e)})
                break
            except Exception as e:
                if attempt == 3:
                    action_rows.append({"客户/发件人": client_name, "错误信息": str(e)})
                else:
                    time.sleep(2)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = output_dir / f"销售跟进与回复方案_{timestamp}.xlsx"
    pd.DataFrame(action_rows).to_excel(out_file, index=False)
    print(f"\n🏆 全部搞定！销售跟进方案已生成: {out_file}")


if __name__ == "__main__":
    main()
