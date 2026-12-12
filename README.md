# 埋点采集服务：事件字典校验、敏感值脱敏与限流

面向埋点上报接口的采集服务。一条事件在入库前依次经过：事件字典校验 → 字段裁剪与 JSON Schema 校验 → 敏感值脱敏 → 双维度令牌桶限流。字典变更通过 Redis pub/sub 与定时刷新热更新，服务无需重启。

## 技术栈与实测版本

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| Python | 3.11 | 与生产一致 |
| FastAPI | 0.165.2 | HTTP 层 |
| SQLAlchemy | 2.1.10 | ORM，schema 由环境变量隔离 |
| Alembic | 1.20.1 | 迁移 |
| psycopg | 3.3.9 | PostgreSQL 驱动 |
| jsonschema | 4.26.0 | Draft 2020-12 校验 |
| redis-py | 6.4.0 | 客户端 |

验收实测使用的中间件均为真实实例：PostgreSQL 16.16、Redis 7.2.14。测试与会话各自使用独立 schema（`trk2608_<随机后缀>`）和独立键前缀（`track:test:<随机后缀>`），不与其他数据混用。

## 目录结构

```
app/
  config.py             # 全部配置来自环境变量
  db.py                 # 引擎与 Session，schema 由 TRACK_DB_SCHEMA 决定
  main.py               # 应用工厂、字典刷新循环、pub/sub 监听、健康检查
  track/
    collect.py          # POST /api/v1/track/collect 主链路
    validation.py       # 未知字段裁剪 + JSON Schema 校验
    redact.py           # 手机号 / 证件号 / 邮箱识别与脱敏
    dict_cache.py       # 事件字典快照，原子替换
    ratelimit.py        # 双桶令牌桶 Lua 脚本
    models.py           # track_event / track_reject_stats
    pubsub.py           # 字典变更订阅线程
migrations/             # Alembic 迁移（含唯一约束与索引）
scripts/                # 四条 AC 的可复现演示脚本
docs/checks/            # 演示脚本与 pytest 的真实输出
tests/                  # 28 个用例，直连真实 PostgreSQL 与 Redis
```

## 采集处理顺序

顺序决定统计口径，实现中固定为：

1. **字典校验**：事件名必须存在于字典且状态为 `active`；`deprecated` 事件照常接收并打标 `deprecated=true`；`disabled` 事件拒绝。
2. **字段裁剪**：按事件的 JSON Schema，未知属性只丢弃该字段并回显在 `dropped_fields`；属性类型错误、缺少必填字段则整条拒绝。
3. **敏感值脱敏**：`props` 中形如手机号、18 位证件号、邮箱的字符串值替换为脱敏标记 `{{PHONE}}` / `{{ID}}` / `{{EMAIL}}`，替换次数写入 `props_redacted`。数字型手机号同样处理；11 位以外的数字、纯短数字不会误伤。
4. **限流**：`anon_id`（或 `contact_id`）与 `IP` 两个维度同时判定，任一维度超限即返回 429。

被拒绝的事件不写 `track_event`，只按 `(stat_date, event_name, reason)` 聚合累加 `track_reject_stats.count`；被限流的事件既不写事件表也不计入拒绝统计（它不是数据错误）。

## 接口

### POST /api/v1/track/collect

```json
{"event": "member_signup", "anon_id": "a-1001", "props": {"phone": "13800138000", "email": "user@example.invalid"}}
```

成功（200）：

```json
{"accepted": true, "event_id": "<uuid>", "event": "member_signup", "deprecated": false, "dropped_fields": [], "redacted": {"total": 2, "phone": 1, "id_card": 0, "email": 1}}
```

校验失败（400）：

```json
{"accepted": false, "error": "unknown_event", "event": "unknown_event", "detail": "event is not in the active dictionary"}
```

触发限流（429，带 `Retry-After`，单位为秒）：

```json
{"accepted": false, "error": "rate_limited", "dimension": "anon", "limit": 300, "window_s": 60, "retry_after": 20}
```

`error` 取值：`unknown_event`、`disabled_event`、`missing_required_prop`、`invalid_prop_type`、`rate_limited`。

### 其他接口

- `POST /api/v1/track/dict/reload`：立即重载字典，仅非生产环境注册（`TRACK_ENV=prod` 时返回 404）。
- `GET /healthz`：返回字典事件数与当前字典版本。

## 事件字典格式

字典存放在 Redis 哈希 `<TRACK_REDIS_PREFIX>:dict:events`：

- 字段名为事件名，值为 JSON：`{"status": "active|deprecated|disabled", "schema": {...}, "description": "..."}`；
- 保留字段 `__updated_at` 记录字典版本；
- 变更发布到 `<TRACK_REDIS_PREFIX>:dict:changed`，监听线程收到消息后立即失效本地快照；
- 兜底为每 `TRACK_DICT_REFRESH_S`（默认 300 秒）一次的轮询刷新，保证最长 5 分钟内生效。

刷新时先构建新字典再整体替换引用，读请求不加锁，因此刷新过程中不会出现半成品字典；Redis 不可达时保留上一份快照继续服务，并记录告警。

## 限流

两个令牌桶由同一段 Lua 脚本原子判定与扣减：

| 维度 | 键 | 默认上限 |
| --- | --- | --- |
| 主体 | `:rl:subject:anon:<anon_id>` 或 `:rl:subject:contact:<contact_id>` | 300 次/分钟 |
| IP | `:rl:ip:<ip>` | 3000 次/分钟 |

补充速率为 `limit / window_s`，桶容量等于上限。`Retry-After` 取两个维度中较慢一个恢复到 1 个令牌所需的整秒数，向下取整后再取 `max(1, ...)`，因此取值恒为 1..60 的整数。客户端 IP 只在 `TRACK_TRUST_FORWARDED=1` 时采信 `X-Forwarded-For`，否则使用直连地址。

## 判定矩阵

| AC | 行为 | 用例 | 证据 |
| --- | --- | --- | --- |
| AC1 未知事件被拒并计入拒绝统计 | 400 + `track_reject_stats` 按日聚合 | `test_unknown_event_rejected_and_counted`、`test_reject_stats_aggregates`、`test_disabled_event_reason`、`test_deprecated_still_accepted`、`test_unknown_prop_dropped`、`test_prop_type_error_drops_event` | `docs/checks/reject-stats.txt`、`docs/checks/pytest.txt` |
| AC2 手机号脱敏后入库 | 入库值为 `{{PHONE}}`，计数加一 | `test_phone_replaced`、`test_nested_redacted`、`test_license_and_email`、`test_number_not_false_positive`、`test_integer_phone_is_redacted` | `docs/checks/redact.txt`、`docs/checks/pytest.txt` |
| AC3 超限返回 429 且带 Retry-After | 429 + 整数 `Retry-After`，事件不入库 | `test_exactly_300_passes_and_301st_rejected`、`test_301st_rejected_with_retry_after`、`test_anon_limit_across_ips`、`test_contact_id_limit`、`test_retry_after_takes_max` | `docs/checks/ratelimit-429.txt`、`docs/checks/pytest.txt` |
| AC4 改字典后 5 分钟内生效 | 无需重启即可接收新事件 | `test_new_event_accepted_within_window`、`test_pubsub_invalidates_immediately`、`test_refresh_does_not_error_inflight`、`test_redis_down_uses_local_snapshot` | `docs/checks/hot-reload.txt`、`docs/checks/pytest.txt` |

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 无 | PostgreSQL 连接串，必填 |
| `REDIS_URL` | 无 | Redis 连接串，必填 |
| `TRACK_DB_SCHEMA` | `public` | 表所在 schema |
| `TRACK_REDIS_PREFIX` | `track` | 字典与限流键前缀 |
| `TRACK_DICT_REFRESH_S` | `300` | 字典轮询间隔（秒） |
| `TRACK_ANON_LIMIT` | `300` | 主体维度每分钟上限 |
| `TRACK_IP_LIMIT` | `3000` | IP 维度每分钟上限 |
| `TRACK_WINDOW_S` | `60` | 限流窗口（秒） |
| `TRACK_REDACT_SUBSTRING` | `1` | 是否在任意字符串中识别敏感片段 |
| `TRACK_TRUST_FORWARDED` | `0` | 是否采信 `X-Forwarded-For` |
| `TRACK_DICT_PUBSUB` | `1` | 是否启用字典变更订阅 |
| `TRACK_ENV` | `dev` | `prod` 时关闭调试接口 |

连接地址、口令一律由部署环境注入，仓库内不保存任何凭据。

## 迁移与运行

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
export DATABASE_URL=...         # 指向可用的 PostgreSQL 16
export REDIS_URL=...            # 指向可用的 Redis 7.2
export TRACK_DB_SCHEMA=track_app
python -m alembic upgrade head  # 建表、索引与唯一约束
python -m uvicorn app.main:app --host 0.0.0.0 --port 8080
```

迁移脚本会先创建 schema，再以该 schema 作为版本表位置，重复执行安全。

## 测试

```bash
python -m pytest -v
```

测试直接连接真实 PostgreSQL 16 与 Redis 7.2；缺少 `DATABASE_URL` 或 `REDIS_URL` 时以退出码 2 明确失败，不会退回内存实现。实测结果：28 个用例全部通过，耗时 119.34 秒。

四条 AC 另有独立的可复现脚本，输出直接写入 `docs/checks/`：

```bash
python scripts/check_reject_stats.py   # AC1
python scripts/check_redact.py         # AC2
python scripts/check_ratelimit.py      # AC3
python scripts/check_hot_reload.py     # AC4
```

## 已知边界

- 脱敏基于正则识别，覆盖中国大陆手机号、18 位居民证件号与常见邮箱格式；其他国家的号码段需要在 `redact.py` 的规则表里扩展。
- 限流按分钟窗口的令牌桶实现，不提供跨实例的精确固定窗口计数；桶状态存在 Redis，多实例共享。
- 字典热更新依赖 Redis 可用；Redis 故障期间沿用上一份快照，新增事件会在恢复后生效。
- `props` 内字符串值未做总长度截断，请求体大小依赖入口反向代理限制；属性名不做字符集白名单。入口层建议配置 `client_max_body_size`（如 256k）与超时。