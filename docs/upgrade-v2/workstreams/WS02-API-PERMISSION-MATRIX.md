# WS02-02 API 权限矩阵

以默认前缀下 FastAPI 实际注册的 Method 和 Path 为准。健康检查供探针使用，登录用于验证凭据并签发令牌，仅这两个入口允许匿名。关闭自动文档与 OpenAPI 路由。根路径和商品目录要求登录，未确认商品目录有匿名访问契约。商品后台和评测用例写操作限管理员，待产品复核。

AUTHENTICATED 允许表中全部已知角色。ROLE_RESTRICTED 另查角色。账户有效要求 AuthAccount.status 为 active，关联用户存在、未软删除且租户一致。受保护请求还核对签名、有效期及账户身份。UserProfile.status 未确认承担登录控制职责，本轮未新增限制。

租户以数据库账户为准，表中列出请求租户的输入位置。资源所有权、同租户用户间访问和资源状态规则未逐项验证，留待 WS02-03。全部受保护路由已检查匿名拒绝，真实数据库测试集中于登录、RBAC 和 Prompt，其他接口的成功业务路径未逐项实测。

| API Method | Path | 认证 | 允许角色 | Tenant 来源 | Resource ACL | Status 校验 |
|---|---|---|---|---|---|---|
| GET | `/api/v1/health` | PUBLIC | 匿名 | 无 | 不适用 | 不适用 |
| POST | `/api/v1/auth/login` | PUBLIC | 匿名 | 请求体定位账户 | 不适用 | 账户有效 |
| GET | `/api/v1/auth/me` | AUTHENTICATED | admin、operator、viewer | 账户 | 不适用 | 账户有效 |
| GET | `/api/v1/users/{user_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/admin/list` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/admin/{product_no}` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/skus/{sku_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/{product_no}/skus` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/{product_no}/reviews` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/products/{product_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/orders` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/orders/{order_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/aftersales` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/aftersales` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/aftersales/{ticket_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/tickets` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/tickets` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/tickets/{ticket_no}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/prompts` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/prompts` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/prompts/render` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/prompts/by-template-key/{template_key}/active` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/prompts/by-scene/{scene}/active` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/prompts/versions/{version_id}/activate` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 租户内查版本，细分待 WS02-03 | 账户有效，激活已实测 |
| POST | `/api/v1/prompts/versions/{version_id}/deactivate` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/prompts/{template_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| PATCH | `/api/v1/prompts/{template_id}` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/prompts/{template_id}/deactivate` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| DELETE | `/api/v1/prompts/{template_id}` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/prompts/{template_id}/versions` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/prompts/{template_id}/versions` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/llm/chat` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/llm/embeddings` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/llm/chat/stream` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/knowledge/documents/upload` | ROLE_RESTRICTED | admin | 账户核对表单 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/knowledge/documents` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/knowledge/search` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/knowledge/ask` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/agents/customer-service/chat` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/agents/shopping-guide/chat` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/agents/operation-copilot/chat` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/generate/product-title` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/generate/product-selling-points` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/generate/product-detail` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/generate/campaign-copy` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/review` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/content/assets/{asset_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/content/assets/{asset_group_id}/versions` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/assets/{asset_id}/submit-review` | ROLE_RESTRICTED | admin、operator | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/assets/{asset_id}/approve` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/content/assets/{asset_id}/reject` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/evaluations/cases` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/evaluations/cases` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/evaluations/cases/{case_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| PATCH | `/api/v1/evaluations/cases/{case_id}` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| DELETE | `/api/v1/evaluations/cases/{case_id}` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/evaluations/rag/run` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/evaluations/agents/run` | ROLE_RESTRICTED | admin | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/evaluations/results` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| GET | `/api/v1/evaluations/report` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/evaluations/datasets` | ROLE_RESTRICTED | admin | 账户核对请求体 | 租户一致 | 账户有效 |
| GET | `/api/v1/evaluations/datasets/{dataset_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 租户一致 | 账户有效 |
| POST | `/api/v1/evaluations/datasets/{dataset_id}/versions` | ROLE_RESTRICTED | admin | 账户核对请求体 | Dataset 和 Case 租户一致 | 账户有效 |
| GET | `/api/v1/evaluations/datasets/{dataset_id}/versions/{version_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | Dataset 与版本匹配 | 账户有效 |
| POST | `/api/v1/evaluations/runs` | ROLE_RESTRICTED | admin | 账户核对请求体 | 版本租户一致 | 账户有效 |
| POST | `/api/v1/evaluations/runs/{run_id}/start` | ROLE_RESTRICTED | admin | 账户核对查询参数 | 仅 Run 创建者 | 仅 PENDING 可启动 |
| GET | `/api/v1/evaluations/runs/{run_id}` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | 租户一致 | 账户有效 |
| GET | `/api/v1/evaluations/runs/{run_id}/results` | AUTHENTICATED | admin、operator、viewer | 账户核对查询参数 | Run 和 Result 租户一致 | 账户有效 |
| POST | `/api/v1/evaluations/compare/prompts` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| POST | `/api/v1/evaluations/compare/retrieval` | AUTHENTICATED | admin、operator、viewer | 账户核对请求体 | 待 WS02-03 核验 | 账户有效 |
| GET | `/` | AUTHENTICATED | admin、operator、viewer | 账户 | 不适用 | 账户有效 |
