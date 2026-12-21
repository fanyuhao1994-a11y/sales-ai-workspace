import subprocess
import sys
from pathlib import Path


def run_step(title: str, script_path: str):
    print(f"\n{'='*55}")
    print(f"▶️  {title}")
    print(f"{'='*55}")
    result = subprocess.run([sys.executable, script_path])
    if result.returncode != 0:
        print(f"\n❌ 【{title}】执行出错，流水线已暂停。")
        sys.exit(1)


def main():
    inbox = Path("data/01_raw_inbox")
    files = [p for p in inbox.iterdir() if p.is_file() and not p.name.startswith((".", "~$"))]

    if not files:
        print("📭 收件箱 data/01_raw_inbox 目前是空的，请先放入客户的 Excel / PDF / 文本文件！")
        return

    print(f"🚀 启动企业级安全销售 AI 流水线（待处理文件数：{len(files)}）")

    # 第一棒：安全脱敏 + 批量提取客户线索
    run_step("阶段 1/2：调用 pii-secure-app 脱敏并批量提取客户线索", "extractor/batch_extract.py")

    # 第二棒：销售助手排优先级 + 生成中英文跟进回复草稿
    run_step("阶段 2/2：销售助手排定优先级并生成跟进回复草稿", "assistant/sales_assistant.py")

    print("\n" + "🎉"*20)
    print("✅ 全流程执行完毕！")
    print("👉 请前往 data/03_sales_outputs/ 打开最新的《销售跟进与回复方案》Excel 表格！")
    print("🎉"*20 + "\n")


if __name__ == "__main__":
    main()