# REQUIREMENT 2608 — 【S3-TRK-004】会员空间平台 · 采集接口的字典校验、敏感值过滤与限流

- 本快照来源：本轮云端 GET /api/v1/problems/2608（2026-12-12 现跑巡检后取数）
- 状态：in_progress | assigned_to_me=true | 类别：security | 难度：medium
- 参考价：8500 分 | 我方中标金额：5270 分（¥52.70）
- 期限：2026-12-14T15:59:59（云端 deadline 字段；如与平台页面不同以平台为准）
- 托管：funded（patrol 显示 funded） | 交付渠道：platform_only
- 返修额度：3 次；交付版本：首版 v1
- 我方提案：delivery/bids/2608-proposal.md（承诺与 AC 冲突时以 AC 为准，并在交付正文说明）

## acceptance_criteria（逐条原文）

1. 未知事件被拒绝并计入拒绝统计（测试）
2. props 中的手机号格式虚构值入库前被替换为占位符（测试）
3. 超过限流返回 429 且带 Retry-After（测试）
4. 修改字典后 5 分钟内新事件可被接收（测试）

## description（完整原文）

【项目背景】客户是一家商务会员空间（约 100 家会员企业），正在从「场地运营方」升级为「产业资源连接平台」（下称「会员空间平台」）：会员数据中台与 CRM、知识库与 SOP 工作台、资源对接与商机流转、招商业务员工作台、微信小程序会员端、官网、管理驾驶舱，以及一组 AI 辅助工具。系统私有化部署在客户自有云账号，数据主权归客户。第一期共 30 周、6 个阶段，拆成 1500 个独立工单，本单是其中之一，由核心团队统一验收、集成。
【统一技术约定】后端 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（pgvector）/ Redis；工作台前端 React + TypeScript + TDesign；小程序为微信原生 + TypeScript + TDesign 小程序组件。业务表统一含 id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at（软删除）；金额一律以「分」存整数；配置与密钥只从环境变量读取；不得引入向境外发送数据的第三方 SDK；依赖其他工单的接口时，用接口桩或 mock 先行，并在 README 写明对接点。
【数据与保密】只用虚构的测试数据，不得使用任何真实个人信息或企业信息；交付物中不出现客户名称；本单信息仅用于完成本单。
【交付方式】代码：GitHub 仓库或 PR 链接（私有仓库请邀请审核），附 README（运行与测试方法）和测试结果；设计：Figma 链接或源文件；文档：Markdown、Word 或 PDF。
【所属阶段】Stage iii 业务框架与小程序 · 模块：埋点与采集
【本单范围】在采集接口中按事件字典逐条校验：事件名必须是 active 事件；props 按 JSON Schema 校验，未知字段只丢弃该字段，类型错误丢弃整条事件；deprecated 事件照常接收并标记。校验失败的事件计入 track_reject_stats（日期、事件名、原因、计数），不写入事件表。props 中出现手机号、证件号、邮箱格式的值时替换为占位符并计数。限流：每个 anon_id 或 contact_id 每分钟 300 条、每个 IP 每分钟 3000 条（Redis 令牌桶），超限返回 429 并带 Retry-After。事件字典每 5 分钟热更新，无需重启服务。
【交付物】校验与过滤中间件、限流器、拒绝统计表与迁移、测试
【依赖】无（可先用接口桩或 mock）

## 通用技术约定（来自订单原文，必须遵守）

- 后端 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（pgvector）/ Redis；前端 React + TypeScript + TDesign；小程序微信原生 + TypeScript + TDesign。
- 业务表统一 id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at（软删除）；金额以「分」存整数；配置与密钥只从环境变量读取；不得引入向境外发送数据的第三方 SDK；依赖其他工单时用接口桩或 mock 并在 README 写明对接点。
- 只用虚构测试数据，不得出现真实个人信息/企业信息/客户名称。
- 交付方式：代码 = GitHub 仓库或 PR 链接（私有仓库邀请审核）+ README + 测试结果；文档 = Markdown/Word/PDF；设计 = Figma 链接或源文件。