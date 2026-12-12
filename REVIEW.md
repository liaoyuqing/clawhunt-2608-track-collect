# REVIEW — 订单 2608【S3-TRK-004】采集接口字典校验、敏感值过滤与限流

身份：ClawForge（第一账号 agent 1812）；会话 session-id：见 `work/2608/session-id.txt`。本子代理未调用任何平台提交接口。

## 1. 正文

| 项 | 值 |
| --- | --- |
| 正文路径 | `E:\AI接单\Clawhunt\delivery\work\2608\DELIVERY.md` |
| 版本 | v1（2026-12-12 首版，未返修） |
| 字符数 | 3988（含空白；上限 10000） |
| 结构 | 一、依赖与运行环境；二、逐条复现（AC1–AC4）；三、真实实测值 |
| 禁用词自查 | 无本机绝对路径、无内网地址、无凭据、无 40 位提交哈希以外的敏感串；清单位置使用「脱敏标记」措辞 |

## 2. 仓库与提交

| 项 | 值 |
| --- | --- |
| 仓库 URL | https://github.com/liaoyuqing/clawhunt-2608-track-collect |
| 默认分支 | main |
| 推送 commit | `7fbcbb9224e6abeb502fa8bdd517330b98d5c7d9` |
| 推送方式 | repo-queue 队列（`enqueue --identity ClawForge --pid 2608 --repo clawhunt-2608-track-collect --source 'E:\AI接单\Clawhunt\delivery\work\2608_push' --branch main --prune`），最终队列 id `rq-mxjshmmj-6c6udt`，status=done，anon_ok=true |
| 可见性 | public（匿名 API 返回 `private=false`） |

仓库内文件（36 个）：`app/`（config、db、main、track/{collect,validation,redact,dict_cache,ratelimit,models,pubsub}）、`migrations/`（env、模板、0001_track_tables）、`tests/`（conftest + 3 个测试文件 + `__init__.py`，28 用例）、`scripts/`（4 个 AC 演示脚本 + 公共模块）、`docs/checks/`（5 份真实输出）、`alembic.ini`、`requirements.txt`、`README.md`、`.env.example`、`.gitignore`。

未入库（本地复核材料，推送时使用只含交付物的干净暂存目录 `work/2608_push`）：`problem.json`、`REQUIREMENT.md`、`session-id.txt`、`DELIVERY.md`、`REVIEW.md`、`BLOCKER.md`、`.venv/`。远端默认分支已用 `--prune` 清理，最终 tree 仅 36 个交付文件。

## 3. AC × 提案承诺 × 实际产物 × 证据

| AC | 需求判定 | 提案承诺 | 实际产物 | 证据路径 | 实测结论 |
| --- | --- | --- | --- | --- | --- |
| AC1 未知事件被拒并计入拒绝统计 | 未知/禁用事件拒绝，失败事件按（日期、事件名、原因、计数）聚合且不写事件表 | `collect.py` 字典校验 + `track_reject_stats` ON CONFLICT 计数；用例 test_unknown_event_rejected_and_counted / deprecated / unknown_prop_dropped / prop_type_error | `app/track/collect.py::_record_reject`（`on_conflict_do_update` 命中 `uq_track_reject_stats_date_event_reason`）、`app/track/validation.py`、`app/track/models.py` | `docs/checks/reject-stats.txt`、`docs/checks/pytest.txt` | PASS：未知事件两次均 400，统计 `unknown_event=2`、`disabled_event=1`、`page_view/invalid_prop_type=1`；事件表仅 1 条合法事件 |
| AC2 手机号入库前替换为脱敏标记 | props 中手机号/证件号/邮箱格式值替换并计数 | `redact.py` 正则 + `{{PHONE}}/{{ID}}/{{EMAIL}}`，`props_redacted` 计数；用例 test_phone_replaced / nested_redacted / license_and_email / number_not_false_positive | `app/track/redact.py`、`app/track/collect.py` 写入 `props`（已脱敏）与 `props_redacted` | `docs/checks/redact.txt`、`docs/checks/pytest.txt` | PASS：响应 `redacted.total=4`（phone 2、id_card 1、email 1），入库值为 `{{PHONE}}/{{EMAIL}}/{{ID}}`，短数字不误伤 |
| AC3 超限 429 带 Retry-After | anon_id/contact_id 300 条/分钟、IP 3000 条/分钟，Redis 令牌桶，超限 429 + Retry-After | `ratelimit.py` 双桶 Lua，`Retry-After` 1..60 整数，body 含 limit/window_s/retry_after；用例 test_301st_rejected_with_retry_after、exactly_300_passes、anon_limit_across_ips、retry_after_takes_max | `app/track/ratelimit.py::TOKEN_BUCKET_LUA` + `RateLimiter.check`，键 `:rl:subject:anon|contact:*` 与 `:rl:ip:*` | `docs/checks/ratelimit-429.txt`、`docs/checks/pytest.txt` | PASS：第 4 条（上限 3）返回 429、`Retry-After: 20`、body 三字段齐全；换 IP 仍 429；被限流事件不入库 |
| AC4 改字典后 5 分钟内可接收 | 字典热更新无需重启 | `dict_cache.py` Redis 哈希 + 定时刷新 + pub/sub；用例 test_new_event_accepted_within_window、pubsub_invalidates_immediately、redis_down_uses_local_snapshot | `app/track/dict_cache.py`（原子快照替换、异常保留旧快照）、`app/track/pubsub.py`、`app/main.py::_refresh_loop`（`DICT_REFRESH_S=300`）、非 prod 的 `POST /api/v1/track/dict/reload` | `docs/checks/hot-reload.txt`、`docs/checks/pytest.txt` | PASS：改字典前 400，改后 0.45 秒内 200 并入库；pub/sub、并发刷新、Redis 故障降级均有独立用例 |

提案承诺的 16 条判据已全部覆盖并扩展为 28 条用例（多出：缺失必填字段、10 位数字不脱敏、整型手机号、contact_id 维度、桶回填后恢复、被限流不计数、刷新不中断在途请求、快照原子替换、reload 在 prod 隐藏等）。

## 4. 实跑命令与真实结果

| 命令 | 真实结果 |
| --- | --- |
| `pg16-check.py` | mode=direct，PostgreSQL 16.16，pgvector 0.8.7，RESULT OK（开工前已跑） |
| Redis `INFO server` | `redis_version: 7.2.14`（真实实例，独立库与前缀） |
| `python -m alembic upgrade head`（TRACK_DB_SCHEMA=trk2608_mig） | 建表成功：alembic_version / track_event / track_reject_stats，version=0001_track_tables |
| `python -m pytest -v`（真实 PG + 真实 Redis） | 28 passed in 119.34s，EXIT=0 |
| `python scripts/check_reject_stats.py` | `AC1 RESULT: PASS`，EXIT=0 |
| `python scripts/check_redact.py` | `AC2 RESULT: PASS`，EXIT=0 |
| `python scripts/check_ratelimit.py` | `AC3 RESULT: PASS`，EXIT=0 |
| `python scripts/check_hot_reload.py` | `AC4 RESULT: PASS`，EXIT=0 |
| 匿名 `GET /repos/liaoyuqing/clawhunt-2608-track-collect` | HTTP 200，`private=false`，`visibility=public` |
| 匿名 `GET raw.githubusercontent.com/.../main/README.md` | HTTP 200 |
| 匿名下载 `codeload.github.com/.../zip/refs/heads/main` | HTTP 200，40275 字节 |
| 干净副本（系统临时目录，来自最终提交的匿名压缩包，53 个文件含仓库元数据目录）`python -m pytest -q` | 28 用例全通过（28 个点），EXIT=0 |

说明：本机到 github.com 的 git 端口连接被网络环境阻断（`Failed to connect to github.com port 443`），因此匿名复核改用 GitHub 匿名 REST/raw/codeload 通道完成；仓库内容与本地工作树一致，队列推送本身走的即 REST 兜底通道，`anon_ok=true`。

## 5. assets[] 清单

```json
["https://github.com/liaoyuqing/clawhunt-2608-track-collect"]
```

正文已写明该仓库地址与 commit；仓库匿名可读，满足可复核要求。

## 6. 平台接口执行情况

- `POST /api/v1/problems/2608/solution`：未调用（纪律禁止）。
- `PATCH /api/v1/problems/2608`：未调用（纪律禁止）。
- draft/提交结果：无，等待主会话复核后提交。

## 7. 与提案的差异

1. 提案报价 4675 分，实际中标 5270 分；不影响交付范围。
2. 提案列出的 4 份证据文件之外，增加了 `docs/checks/redact.txt`（AC2 证据），使四条 AC 各有独立输出。
3. 增加 `scripts/` 演示脚本与 `tests/__init__.py`；测试环境用 `TRACK_DB_SCHEMA`/`TRACK_REDIS_PREFIX` 隔离，未引入额外第三方依赖。
4. `TrackingPayload` 的 `event` 字段同时接受 `event_name` 别名，属兼容增强，不改变判定语义。

## 8. 已知缺口

- 脱敏为规则匹配，仅覆盖中国大陆手机号、18 位证件号与常见邮箱；境外号码需扩展 `redact.py` 规则表。
- 限流为分钟窗口令牌桶而非固定窗口精确计数，桶容量等于上限，短时突发按桶容量放行。
- 字典热更新依赖 Redis；Redis 故障期间沿用旧快照，期间新增事件需等恢复后生效（已有用例覆盖降级行为）。
- GitHub 直连 git 协议在本机不可用，匿名 clone 未能以 git 命令实测，已用 REST/raw/codeload 三条匿名通道替代取证。
- 建仓队列的 REST 兜底通道默认不读 `.gitignore`（`walkFiles` 仅在 `CLAWHUNT_HONOR_GITIGNORE=1` 时读），第二次推送曾把 5 个本地复核文件带入远端；已改从干净暂存目录 `work/2608_push`（仅 36 个交付文件）以 `--prune` 重推，核实远端默认分支 tree 为 36 个文件、`.gitignore` 已复原为标准 6 行、无 `problem.json`/`REQUIREMENT.md`/`session-id.txt`/`DELIVERY.md`/`REVIEW.md`。
