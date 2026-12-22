<div align="center">

# pii-gateway

**给 LLM 应用加一层隐私闸门：请求发出前自动脱敏，响应返回后自动还原。**

An OpenAI-compatible privacy gateway that masks PII before LLM requests and restores it in responses.

[![CI](https://github.com/PandouPower/pii-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/PandouPower/pii-gateway/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)

</div>

---

## 为什么需要它

把客户资料、合同、聊天记录发给大模型之前，大多数团队只有三个选择：

1. **不发** —— 业务做不了
2. **直接发** —— 数据合规过不了
3. **自己写正则** —— 每个项目重写一遍，响应里的占位符还原不了，出了问题没有审计

pii-gateway 把这件事做成一层独立、可自托管的代理：应用照常调用 OpenAI 兼容接口，网关在中间把手机号、身份证、邮箱、银行卡、车牌、人名/机构名/地名等敏感信息替换成 `[PHONE_1]` 这样的占位符；模型返回后，再把占位符还原成原文。**上游模型永远看不到明文。**

## 工作方式

```mermaid
flowchart LR
    A[你的应用] -->|1. 原始请求| B[pii-gateway]
    B -->|2. 脱敏后的请求| C[上游 LLM]
    C -->|3. 含占位符的响应| B
    B -->|4. 还原后的响应| A
    B -.-> D[(审计日志：类型 / 数量 / 耗时，不含明文)]
```

## 当前状态（v0.1.0 开发中）

- [x] 可逆脱敏引擎：手机号 / 邮箱 / 身份证（校验位）/ 银行卡（Luhn）/ 车牌 + jieba 人名 / 机构名 / 地名 + 自定义正则 + 白名单
- [x] `/v1/mask`、`/v1/restore` 接口
- [x] 按会话隔离的占位符映射 + TTL
- [ ] OpenAI 兼容代理 `/v1/chat/completions`（含 SSE 流式还原）
- [ ] 审计日志持久化
- [ ] Web 演示页

## 快速开始

### 本地运行

```bash
git clone https://github.com/PandouPower/pii-gateway.git
cd pii-gateway
pip install -e ".[dev]"
uvicorn pii_gateway.main:app --reload --port 8000
```

### Docker

```bash
docker compose up --build
```

### 试一下

```bash
curl -s http://localhost:8000/v1/mask \
  -H "Content-Type: application/json" \
  -d '{"text": "客户王女士电话 13812345678，邮箱 wang@example.com", "session_id": "demo"}'
```

返回：

```json
{
  "text": "客户[PERSON_1]电话 [PHONE_1]，邮箱 [EMAIL_1]",
  "entities": [
    {"type": "email", "placeholder": "[EMAIL_1]"},
    {"type": "phone_cn", "placeholder": "[PHONE_1]"},
    {"type": "person_name", "placeholder": "[PERSON_1]"}
  ]
}
```

模型回复 `已登记 [PHONE_1]` 后，调用 `/v1/restore` 即可还原：

```bash
curl -s http://localhost:8000/v1/restore \
  -H "Content-Type: application/json" \
  -d '{"text": "已登记 [PHONE_1]", "session_id": "demo"}'
```

## 配置

复制 `config.example.yaml` 为 `config.yaml`，用环境变量 `PII_GATEWAY_CONFIG` 指定路径；API Key 只从环境变量读取，不写进配置文件。

| 配置项 | 说明 | 默认值 |
| --- | --- | --- |
| `masking.rules` | 启用的内置规则 | 全部 |
| `masking.whitelist` | 永不脱敏的字符串 | `[]` |
| `masking.custom_patterns` | 自定义正则规则 | `[]` |
| `session.ttl_seconds` | 占位符映射有效期 | `1800` |
| `storage.audit_db` | 审计日志路径 | `data/audit.db` |

## 设计取舍

- **先正则，后 NER**：正则规则可预测、可单测，身份证走 GB 11643 校验位、银行卡走 Luhn 校验过滤误报；人名 / 机构名 / 地名用 jieba 词性标注在正则脱敏之后补充，误伤交给白名单兜底。
- **映射只在内存**：占位符到原文的映射只存在进程内存并带 TTL，不落盘，重启即失效。
- **按会话隔离**：不同 `session_id` 的占位符互不可见，避免串话和越权还原。

## 已知局限

- jieba 人名 / 机构名 / 地名识别召回有限，公司简称、新词可能漏检，需要时用自定义正则补充
- 暂不支持图片、PDF 等非文本输入
- SSE 流式还原正在开发中

## Roadmap

- **v0.1** OpenAI 兼容代理，支持非流式与 SSE 流式还原
- **v0.2** 审计日志持久化、mask / hash 脱敏策略
- **v0.3** Web 演示页、可观测指标

## License

[MIT](LICENSE)
