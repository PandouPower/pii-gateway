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
- [x] OpenAI 兼容代理 `/v1/chat/completions`（非流式 + SSE 流式跨 chunk 还原）
- [x] 审计日志持久化（SQLite，只存实体类型 / 数量 / 耗时 / token，不落明文）+ `GET /v1/audit`
- [x] Web 演示页（`http://localhost:8000/`）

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

启动后打开 `http://localhost:8000/` 有一个演示页：输入一段带隐私信息的文本，直接看到“脱敏后 / 模型看到的 / 还原后”的对比和审计记录。

也可以直接用 curl：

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

### 作为代理使用

把 `config.yaml` 里的 `upstream.base_url` 指向任意 OpenAI 兼容端点，并设置环境变量 `UPSTREAM_API_KEY`（变量名由 `upstream.api_key_env` 指定），然后直接把请求发给网关：

```bash
curl -s http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "X-Session-Id: demo" \
  -d '{"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "帮我登记王女士电话 13812345678"}]}'
```

网关先把 `messages` 里的敏感信息替换成占位符再转发，上游模型只看到 `[PERSON_1]`、`[PHONE_1]`；响应返回时自动还原成原文。`stream: true` 时按 SSE 透传，占位符被切到多个 chunk 也能完整还原。

每次请求都会写一条审计记录（request_id、会话、模型、状态码、命中实体类型与数量、耗时、token），**不记录任何明文**：

```bash
curl -s "http://localhost:8000/v1/audit?limit=5"
```

会话范围默认取请求头 `X-Session-Id`，没有时取请求体里的 `user` 字段，再没有就是 `default`。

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
- **流式还原按 chunk 缓冲**：占位符可能被 SSE 切到两个 chunk 里（如 `[PHO` + `NE_1]`），`StreamRestorer` 会把末尾疑似占位符的片段留到下一个 chunk 再还原，`[DONE]` 之前 flush 剩余内容。
- **审计不落明文**：审计表只存实体类型、数量、耗时和 token，排障时足够定位问题，又不会变成新的泄露点。
- **按会话隔离**：不同 `session_id` 的占位符互不可见，避免串话和越权还原。

## 已知局限

- jieba 人名 / 机构名 / 地名识别召回有限，公司简称、新词可能漏检，需要时用自定义正则补充；也会误标（例如把「银行卡」「支付宝」标成人名），内置停用词表兜底，其余可用白名单处理
- 暂不支持图片、PDF 等非文本输入；只脱敏 `messages` 中的文本，`tools` 定义等字段原样透传
- 占位符映射只在单进程内存里，多副本部署时同一会话需要粘到同一实例（共享存储规划在后续版本）

## Roadmap

- **v0.1** OpenAI 兼容代理，支持非流式与 SSE 流式还原
- **v0.2** mask / hash 脱敏策略、多副本共享会话映射
- **v0.3** Web 演示页、可观测指标

## License

[MIT](LICENSE)
