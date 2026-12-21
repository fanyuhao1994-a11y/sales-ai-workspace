# sales-ai-workspace

两阶段 B2B 销售线索提取与跟进草稿生成流水线，使用 OpenAI Structured Outputs（默认 `gpt-6-luna` + `reasoning_effort=none`），支持批量读取询价文件与展会名片并导出 Excel 跟进方案。

## 功能流程

1. **阶段 1（`extractor/batch_extract.py`）：** 读取 `data/01_raw_inbox/` 中的文件，调用 `extractor/pii_bridge.py` 对文本类内容脱敏后提取结构化线索，再还原敏感字段并输出到 `data/02_extracted/`，处理完成后自动按日期归档到 `data/01_archived/`。
2. **阶段 2（`assistant/sales_assistant.py`）：** 读取最新线索汇总表，加急客户自动置顶，逐条生成优先级、待确认参数清单与中英文回复草稿，输出到 `data/03_sales_outputs/`。

## 支持格式与隐私边界

- **经过 `pii_bridge.py` 脱敏再发送：** `.xlsx`、`.xls`、`.txt`、`.csv`、`.md`
  - 当本地 `pii-secure-app` 服务（`http://localhost:3000/api/v1/sanitize-text`）在运行时，交由该服务执行完整脱敏。
  - 若服务未启动，自动回退到本地正则规则，**仅脱敏中国大陆 11 位手机号（`1[3-9]\d{9}`）**，不涵盖邮箱等其他敏感信息。
- **以原始 Base64 字节直接发送至 OpenAI API（不经过本地文本脱敏）：** `.pdf`、`.jpg`、`.jpeg`、`.png`、`.webp`（处理含敏感信息的真实名片或 PDF 时请留意）。

## 目录结构

```text
.
├── run_pipeline.py
├── extractor/
│   ├── batch_extract.py
│   └── pii_bridge.py
├── assistant/
│   └── sales_assistant.py
├── data/
│   ├── 01_raw_inbox/
│   ├── 01_archived/
│   ├── 02_extracted/
│   └── 03_sales_outputs/
├── requirements.txt
└── .env.example
```

> `.env`、`code_artifact.md`、`data/` 下的业务文件及所有 `.xlsx`/`.xls` 均已通过 `.gitignore` 排除，仅保留空的目录占位文件。

## 快速开始

1. 安装依赖（兼容 Python 3.9+；`openai` 锁定 `2.x`）：

```bash
python3 -m pip install -r requirements.txt
```

2. 配置环境变量：

```bash
cp .env.example .env
```

在 `.env` 中填入真实的 `OPENAI_API_KEY`（可选调整 `OPENAI_MODEL`、`OPENAI_REASONING_EFFORT`）。如需完整脱敏（含邮箱等字段），请先启动本地 `pii-secure-app` 并监听 `http://localhost:3000/api/v1/sanitize-text`。

3. 将待处理询价文件放入 `data/01_raw_inbox/`（虚构示例）：

```text
发件人：张工（示例机械有限公司）
手机：13800000000
内容：需 20 件不锈钢波纹管报价，下周三前要货，请今日回复。
```

4. 运行流水线：

```bash
python3 run_pipeline.py
```
