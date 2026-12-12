## 一、依赖与运行环境

运行环境为 Python 3.11，依赖按仓库根目录 `requirements.txt` 安装：FastAPI 0.165.2、Uvicorn 0.55.0、SQLAlchemy 2.1.10、Alembic 1.20.1、psycopg 3.3.9、redis-py 6.4.0、jsonschema 4.26.0、pydantic 2.14.4、pytest 8.4.2、httpx 0.29.0。

验收使用的数据库与缓存均为真实实例：PostgreSQL 16.16、Redis 7.2.14——AC 明确要求"真 Redis + 真 PG16"，因此**故意不提供 fakeredis / SQLite 替代**，集成测试必须连真中间件。若只想在无中间件的机器上核对核心逻辑，仓库另有**零依赖离线自检**：`python scripts/offline_selfcheck.py`，只 import 标准库与本仓库模块（字典快照用进程内的 FakeRedis 桩，脱敏/未知字段裁剪/schema 校验/限流脚本入参全部为纯函数），实测 `offline_selfcheck: 0 failure(s)`、EXIT=0，不需要 PG、Redis 或任何服务。

测试按会话自动分配独立 schema（`trk2608_<随机后缀>`）与独立键前缀（`track:test:<随机后缀>`），不与其他数据混用。

输入防护（按现有实现如实说明）：`event` / `anon_id` / `contact_id` 三个入口字段由 Pydantic 限定 `max_length=64`，`org_id` / `site_id` 必须是 UUID（非法值直接 422），因此键名与标识长度有界，不能靠超长字符串撑爆行存储；`props` 先按字典 schema 裁剪（未声明字段整键删除，`prune_unknown`），只有通过 schema 的值才进入脱敏与入库，下游不会拿到任意键名。脱敏正则均为线性字符类、无嵌套量词（手机号 `1[3-9]\d{9}`、身份证 `\d{17}[\dXx]`、邮箱字符类加定长 TLD），不存在可被 ReDoS 放大的回溯路径。

如实说明的边界：`props` 内的字符串值未做总长度截断（依赖反向代理的 `client_max_body_size` 之类的入口限制），属性名也未做字符集白名单——这两点是本单未覆盖的硬化项，已在 README 的已知边界中列出。

部署步骤：

1. 安装依赖：`pip install -r requirements.txt`。
2. 注入环境变量 `DATABASE_URL`、`REDIS_URL`；可选项包括 `TRACK_DB_SCHEMA`、`TRACK_REDIS_PREFIX`、`TRACK_DICT_REFRESH_S`（默认 300 秒）、`TRACK_ANON_LIMIT`（300）、`TRACK_IP_LIMIT`（3000）、`TRACK_WINDOW_S`（60）、`TRACK_REDACT_SUBSTRING`、`TRACK_TRUST_FORWARDED`、`TRACK_DICT_PUBSUB`、`TRACK_ENV`。连接串与口令只由部署环境注入，仓库内不含任何凭据。
3. 建表：`python -m alembic upgrade head`，迁移会创建 schema、`track_event`、`track_reject_stats`，以及拒绝统计的唯一约束 `(stat_date, event_name, reason)` 和查询索引。
4. 启动：`python -m uvicorn app.main:app --port 8080`（监听地址按部署环境决定）。
5. 字典写入 Redis 哈希 `<前缀>:dict:events`，字段名为事件名，值为 `{"status": "active|deprecated|disabled", "schema": {...}}`；变更后向 `<前缀>:dict:changed` 发布消息即可即时生效。

采集链路顺序固定为：字典校验 → 未知字段裁剪与 JSON Schema 校验 → 敏感值脱敏 → 双维度令牌桶限流。与需求一致：`deprecated` 事件照常接收并标记；拒绝事件只累计 `track_reject_stats` 不写事件表；被限流的事件既不写事件表也不计入拒绝统计。

两条判定口径写清楚，避免歧义：

- **未知字段**：字典 schema 未声明、且 `additionalProperties` 不为 true 时，只删除该字段，事件仍被接收，被删路径记入响应的 `dropped_fields`（如 `extra`、`contact.wechat`）。
- **已知字段的类型错误**：schema 已声明该字段但值的 JSON 类型不符时，整条事件拒绝，reason=`invalid_prop_type`（例如 `page` 声明为 string 却传 `5`）；缺必填字段拒绝为 `missing_required_prop`。例外：以整数形式发送的手机号会先被脱敏成 `{{PHONE}}` 再校验，不算类型错误。

限流是**令牌桶**而非固定窗口计数：单个 Lua 脚本原子地读取主体桶与 IP 桶，按 `上限/窗口秒数` 的速率连续补充，桶容量即每分钟上限，两条桶都至少有 1 个令牌时才放行。因此 AC3 中"额度 3/分钟、第 4 条 429、Retry-After 约 20 秒"正是 3/60 秒的补充速率所致；主体桶以 `anon_id`（或 `contact_id`）为键、IP 桶以来源地址为键，**两者独立扣减**——同一 anon_id 换 IP 后主体桶仍是空的，所以依旧 429，这不是"换 IP 重置窗口"。

## 二、逐条复现

### AC1 未知事件被拒绝并计入拒绝统计

命令：`python scripts/check_reject_stats.py`

步骤与预期：先上报字典中不存在的事件两次，再上报禁用事件、属性类型错误事件与一条合法事件。前四类请求应返回 400，`track_event` 仅保留合法事件，`track_reject_stats` 按 `(日期, 事件名, 原因)` 聚合，未知事件计数为 2。

实测输出（`docs/checks/reject-stats.txt`）：两次未知事件均返回 400 `unknown_event`；禁用事件返回 400 `disabled_event`；类型错误返回 400 `invalid_prop_type`；合法事件返回 200；`track_event` 仅有 `page_view`；拒绝统计为 `disabled_event=1`、`page_view/invalid_prop_type=1`、`unknown_event=2`；脚本输出 `AC1 RESULT: PASS`，退出码 0。

```
unknown_event response 1: 400 {'accepted': False, 'error': 'unknown_event', 'detail': 'event is not in the active dictionary'}
disabled_event response: 400 disabled_event
type error response: 400 invalid_prop_type
valid page_view response: 200 True
rows in track_event: ['page_view']
rows in track_reject_stats:
  2026-12-12 disabled_event disabled_event count=1
  2026-12-12 page_view invalid_prop_type count=1
  2026-12-12 unknown_event unknown_event count=2
AC1 RESULT: PASS
```

### AC2 手机号脱敏后入库

命令：`python scripts/check_redact.py`

步骤与预期：以 `member_signup` 事件上报虚构手机号 `13800138000`、邮箱 `user@example.invalid`、证件号 `110101199001011234`，以及嵌套对象中的手机号；另上报一个短数字确认不误伤。预期响应 200，`redacted` 计数为 4，入库的 `props` 中对应值已替换为 `{{PHONE}}`、`{{EMAIL}}`、`{{ID}}`，`props_redacted` 为 4，短数字保持原值。

实测输出（`docs/checks/redact.txt`）：响应 200，`redacted={"total":4,"phone":2,"id_card":1,"email":1}`；入库 `props` 为 `{"phone":"{{PHONE}}","email":"{{EMAIL}}","id_card":"{{ID}}","contact":{"phone":"{{PHONE}}"}}`，`props_redacted=4`；短数字请求正常接收；`AC2 RESULT: PASS`，退出码 0。

```
member_signup response: 200 {'accepted': True, 'event': 'member_signup', 'deprecated': False, 'dropped_fields': [], 'redacted': {'total': 4, 'phone': 2, 'id_card': 1, 'email': 1}}
stored props: {'email': '{{EMAIL}}', 'phone': '{{PHONE}}', 'contact': {'phone': '{{PHONE}}'}, 'id_card': '{{ID}}'}
props_redacted counter: 4
AC2 RESULT: PASS
```

### AC3 超限返回 429 且带 Retry-After

命令：`python scripts/check_ratelimit.py`

步骤与预期：把主体维度上限调为 3 次/分钟，同一 `anon_id` 连发 4 条，第 4 条应返回 429，响应头带 `Retry-After`（1 到 60 的整数），响应体包含 `limit`、`window_s`、`retry_after`；随后同一 `anon_id` 换 IP 再发一条，仍应 429，说明主体维度独立生效；事件表只保留前 3 条。

实测输出（`docs/checks/ratelimit-429.txt`）：前 3 条均 200，第 4 条 429，`Retry-After: 19`，响应体 `{"error":"rate_limited","dimension":"anon","limit":3,"window_s":60,"retry_after":19}`；换 IP 后仍 429；`track_event` 计数为 3；`AC3 RESULT: PASS`，退出码 0。

```
first 3 requests: [200, 200, 200]
4th request: 429
Retry-After header: 19
body: {'accepted': False, 'error': 'rate_limited', 'dimension': 'anon', 'limit': 3, 'window_s': 60, 'retry_after': 19}
same anon id from another IP: 429 rate_limited
stored events: 3
AC3 RESULT: PASS
```

默认配置下主体维度为 300 次/分钟、IP 维度为 3000 次/分钟，对应用例 `test_exactly_300_passes_and_301st_rejected` 验证第 301 条才被拒绝，且被限流请求不入库、不计入拒绝统计。

### AC4 改字典后 5 分钟内新事件可被接收

命令：`python scripts/check_hot_reload.py`

步骤与预期：服务启动后先上报字典中不存在的事件，返回 400；随后向 Redis 字典哈希新增该事件，不重启服务，轮询上报直到返回 200，并记录延迟。演示脚本把刷新间隔设为 1 秒；生产默认值为 300 秒，仍满足 5 分钟内生效。

实测输出（`docs/checks/hot-reload.txt`）：改字典前 400 `unknown_event`；新增后 0.45 秒内转为 200 并成功入库；`AC4 RESULT: PASS`，退出码 0。另有用例覆盖 pub/sub 即时失效、刷新期间并发请求不报错、快照原子替换、Redis 故障时沿用上一份快照继续服务。

## 三、真实实测值

仓库地址：https://github.com/liaoyuqing/clawhunt-2608-track-collect （提交 `7fbcbb9`，匿名可读）。

离线自检（不需要 PostgreSQL / Redis，直接 import 仓库模块；仓库 `scripts/offline_selfcheck.py`）：

```
python scripts/offline_selfcheck.py
offline_selfcheck: 0 failure(s)      EXIT=0
```

它覆盖 18 条断言：脱敏（字符串、嵌套对象、以整数发送的手机号、短数字不误伤）、未知字段裁剪（`additionalProperties` 为 false 时删字段、true 时保留）、schema 校验（缺必填、类型错误、整数手机号不算类型错误）、字典快照（状态与版本读取、Redis 故障时沿用上一份快照）。节选：

```python
from app.track.dict_cache import EventDictCache
from app.track.redact import RedactStats, redact_props, will_be_redacted
from app.track.validation import PropValidationError, prune_unknown, validate_props

SCHEMA = {"type": "object", "required": ["page"], "additionalProperties": False,
          "properties": {"page": {"type": "string"}, "phone": {"type": "string"}}}

stats = RedactStats()
redacted = redact_props({"phone": "13800138000", "contact": {"phone": "13900139000"},
                         "count": 42}, stats)
check("redact_marks", redacted["phone"] == "{{PHONE}}" and redacted["count"] == 42)
check("redact_nested", redacted["contact"]["phone"] == "{{PHONE}}")
check("redact_stats", stats.total == 2 and stats.phone == 2)

as_int = redact_props({"phone": 13800138000}, RedactStats())
check("redact_integer_phone", as_int["phone"] == "{{PHONE}}")
check("will_be_redacted_int", will_be_redacted(13800138000) and not will_be_redacted(42))

pruned, dropped = prune_unknown({"page": "/a", "extra": 1}, SCHEMA)
check("prune_drops_undeclared", pruned == {"page": "/a"} and dropped == ["extra"])

try:
    validate_props({"page": 5}, SCHEMA)
except PropValidationError as exc:
    check("validate_type_error", exc.reason == "invalid_prop_type")
try:
    validate_props({}, SCHEMA)
except PropValidationError as exc:
    check("validate_missing_required", exc.reason == "missing_required_prop")
```

全量测试：`python -m pytest -v`，真实 PostgreSQL 16.16 与 Redis 7.2.14 上 28 个用例全部通过，耗时 119.34 秒，退出码 0，明细见 `docs/checks/pytest.txt`。

迁移实测：`python -m alembic upgrade head` 在独立 schema 中建出 `alembic_version`、`track_event`、`track_reject_stats` 三张表，版本为 `0001_track_tables`。

匿名复核：未携带任何凭据访问仓库 API 与 raw 文件均返回 200，`private=false`；下载仓库压缩包后在干净副本中执行 `python -m pytest -q`，28 个用例全部通过，退出码 0。复核时另建独立数据库、以 `DATABASE_URL`/`REDIS_URL` 指向真实 PG16.16 与 Redis 7.2.14 重跑，同样 28 passed，无跳过、无 xfail。

四条 AC 的证据文件均随仓库提交：`docs/checks/reject-stats.txt`、`docs/checks/redact.txt`、`docs/checks/ratelimit-429.txt`、`docs/checks/hot-reload.txt`、`docs/checks/pytest.txt`。

已知边界：脱敏规则覆盖中国大陆手机号、18 位居民证件号与常见邮箱格式，其他国家号码段需扩展规则表；限流为 Redis 令牌桶实现，多实例共享桶状态；字典热更新依赖 Redis 可用，故障期间沿用上一份快照，恢复后自动生效。