import base64
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import List, Literal, Optional
import pandas as pd
from openai import AuthenticationError, BadRequestError, OpenAI
from pydantic import BaseModel, Field

from pii_bridge import mask_sensitive_text, restore_sensitive_data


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


class SalesLeadItem(BaseModel):
    client_name: str = Field(
        description="客户名称（若是名片，请整理为：公司名称 - 姓名 职位，例如：示例科技公司 - 王先生 采购经理）"
    )
    contact_info: Optional[str] = Field(
        default=None, description="联系电话、手机、邮箱或微信号（遇到 [PHONE_1] 等占位符请原样保留）"
    )
    urgency: Literal["加急", "常规"] = Field(
        description="判断紧急程度：明确提到急需、今天/本周/下周前要货或报价的标为'加急'；纯名片或常规咨询一律标为'常规'"
    )
    core_requirement: str = Field(
        description="核心需求或名片备注（若有手写备注或询价内容请重点写出；若是纯名片无明确询价，请写：展会名片收集，主营[业务方向]，待常规跟进）"
    )
    deadline: Optional[str] = Field(
        default=None, description="明确提到的截止时间或期望交期；没提则留空"
    )
    budget_or_qty: Optional[str] = Field(
        default=None, description="提到的采购数量、起订量或预算金额；没提则留空"
    )


class FileLeadsReport(BaseModel):
    leads: List[SalesLeadItem] = Field(
        description="从该文件或图片中提取出的所有独立客户线索列表（如果一张照片里拍了多张名片，请全部逐张提取）"
    )


IMAGE_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def build_safe_contents(file_path: Path):
    suffix = file_path.suffix.lower()
    prompt = (
        f"你是一名精密配件与工业品销售助理。请仔细阅读文件或图片（文件名：{file_path.name}），提取所有销售线索。\n"
        f"如果是名片照片，请仔细辨认印刷体文字（公司、姓名、职位、电话、邮箱）以及任何手写备注；"
        f"如果一张图里有多张名片，请逐一拆分成多条记录。"
    )

    if suffix in {".xlsx", ".xls"}:
        sheets = pd.read_excel(file_path, sheet_name=None)
        parts = [f"--- 工作表: {name} ---\n{df.to_csv(index=False)}" for name, df in sheets.items()]
        raw_text = "\n\n".join(parts)
        safe_text, mapping = mask_sensitive_text(raw_text)
        return f"{prompt}\n\n{safe_text}", mapping

    elif suffix in {".txt", ".csv", ".md"}:
        raw_text = file_path.read_text(encoding="utf-8", errors="ignore")
        safe_text, mapping = mask_sensitive_text(raw_text)
        return f"{prompt}\n\n文件内容：\n{safe_text}", mapping

    elif suffix == ".pdf":
        b64_data = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return [
            {
                "type": "file",
                "file": {
                    "filename": file_path.name,
                    "file_data": f"data:application/pdf;base64,{b64_data}",
                },
            },
            {"type": "text", "text": prompt},
        ], {}

    elif suffix in IMAGE_MIME_TYPES:
        print("      📸 检测到图片文件，启用多模态视觉识别（支持名片与手写备注）")
        b64_data = base64.b64encode(file_path.read_bytes()).decode("ascii")
        mime_type = IMAGE_MIME_TYPES[suffix]
        return [
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{b64_data}"},
            },
            {"type": "text", "text": prompt},
        ], {}

    else:
        print(f"⚠️ 跳过不支持的文件: {file_path.name}")
        return None, {}


def extract_with_retry(
    client: OpenAI,
    model: str,
    reasoning_effort: str,
    system_prompt: str,
    user_content,
    max_retries: int = 3,
) -> FileLeadsReport:
    kwargs = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "response_format": FileLeadsReport,
    }
    if reasoning_effort:
        kwargs["reasoning_effort"] = reasoning_effort
    if reasoning_effort == "none":
        kwargs["temperature"] = 0.0

    for attempt in range(1, max_retries + 1):
        try:
            resp = client.chat.completions.parse(**kwargs)
            usage_str = _format_usage(getattr(resp, "usage", None))
            if usage_str:
                print(f"      📊 token 用量：{usage_str}")
            msg = resp.choices[0].message
            if getattr(msg, "refusal", None):
                raise RuntimeError(f"模型拒绝输出：{msg.refusal}")
            if msg.parsed is None:
                raise RuntimeError("模型未返回可解析的结构化结果")
            return msg.parsed
        except (AuthenticationError, BadRequestError):
            raise
        except Exception as e:
            if attempt == max_retries:
                raise e
            print(f"      ⚠️ 网络波动 ({e})，2秒后进行第 {attempt + 1} 次重试...")
            time.sleep(2)


def archive_file(file_path: Path, archive_root: Path) -> Path:
    today_folder = archive_root / datetime.now().strftime("%Y%m%d")
    today_folder.mkdir(parents=True, exist_ok=True)

    target_path = today_folder / file_path.name
    if target_path.exists():
        time_suffix = datetime.now().strftime("%H%M%S")
        target_path = today_folder / f"{file_path.stem}_{time_suffix}{file_path.suffix}"

    shutil.move(str(file_path), str(target_path))
    return target_path


def main():
    inbox_dir = Path("data/01_raw_inbox")
    archive_dir = Path("data/01_archived")
    output_dir = Path("data/02_extracted")

    files = [
        p for p in sorted(inbox_dir.iterdir())
        if p.is_file() and not p.name.startswith((".", "~$"))
    ]

    if not files:
        print("❌ 收件箱 data/01_raw_inbox 是空的！请先放入测试文件或名片照片。")
        return

    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("未检测到 OPENAI_API_KEY，请先在根目录 .env 中配置。")

    model = os.getenv("OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna"
    reasoning_effort = os.getenv("OPENAI_REASONING_EFFORT", "none").strip() or "none"
    system_prompt = (
        "严格依据文件或图片内容提取所有销售线索，"
        "遇到 [PHONE_x] 或 [EMAIL_x] 占位符时原样保留，不要编造不存在的数据。"
    )

    client = OpenAI(max_retries=0)
    rows = []
    succeeded_files = []
    print(f"⚡ 共发现 {len(files)} 个文件，使用模型 {model} (reasoning_effort={reasoning_effort}) 开始安全提取...")

    for idx, path in enumerate(files, start=1):
        print(f"   [{idx}/{len(files)}] 正在处理: {path.name} ...")
        user_content, mapping = build_safe_contents(path)
        if user_content is None:
            continue

        try:
            report = extract_with_retry(
                client, model, reasoning_effort, system_prompt, user_content
            )
            for lead in report.leads:
                raw_row = {
                    "源文件名": path.name,
                    "客户/发件人": lead.client_name,
                    "联系方式": lead.contact_info,
                    "是否加急": lead.urgency,
                    "核心需求": lead.core_requirement,
                    "交期/时间节点": lead.deadline,
                    "数量/预算": lead.budget_or_qty,
                }
                rows.append(restore_sensitive_data(raw_row, mapping))
            succeeded_files.append(path)
        except Exception as e:
            rows.append({"源文件名": path.name, "错误信息": str(e)})

    if not rows:
        print("⚠️ 没有可保存的提取结果。")
        return

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = output_dir / f"leads_summary_{timestamp}.xlsx"
    pd.DataFrame(rows).to_excel(output_file, index=False)
    print(f"\n🎉 安全提取完成！共提取 {len(rows)} 条线索，已保存到: {output_file}")

    if succeeded_files:
        print(f"📦 正在将 {len(succeeded_files)} 个已处理文件移入归档文件夹...")
        for path in succeeded_files:
            archived_to = archive_file(path, archive_dir)
            print(f"   ✅ 已归档: {path.name} -> {archived_to}")


if __name__ == "__main__":
    main()
