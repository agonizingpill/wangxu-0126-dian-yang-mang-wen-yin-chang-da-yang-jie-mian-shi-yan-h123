# 撤样操作 · 甲乙丙同场试读

本篇把题面里的印厂故事逐条对应到本服务的命令、表和不变量。一键重放与核验：

```sh
python3 -m app scenario            # 一次性临时库，stdout 输出 JSON 核验报告
python3 -m unittest tests.test_recalls -v
```

把场景装进持久库后可用 CLI/HTTP 继续查询：

```sh
python3 -m app --database ./data/trial.sqlite3 scenario
python3 -m app --database ./data/trial.sqlite3 call list-recall-orders \
  --role viewer --body '{"campaign": "trial-read-20261211", "limit": 500}'
```

## 故事与机制对照

| 题面事实 | 系统落点 | 报告中的核验 |
|---|---|---|
| 同一场试读备甲乙丙三款界面 | 活动 `trial-read-20261211` 下三个 active variant：`v-jia`/`v-yi`/`v-bing`，各挂一个互斥分流桶（40/35/25） | `three_proof_variants` |
| 三款各 24 份曝光回执 | `exposure` 登记 `rcpt-{jia,yi,bing}-00..23`，共 72 条 | `24_exposure_receipts_per_variant`、`72_canonical_receipts_total` |
| 甲乙各 24 份验样记录，丙未验完 | 甲 24 条 `fuse`（前 23 条 0/5 清，第 24 条为晚到复检）；乙 24 条全清；丙 0 条 | `inspection_records_24_24_0` |
| 甲查出四处错点、到停发线 | 晚到复检 `insp-jia-23`：`failures=4, threshold=4`，`failures >= threshold` 即熔断 | `late_recheck_confirms_jia_at_stop_line` |
| 连验清的乙也领不到（旧的活动级一刀切） | `proof_traffic.variant_quality` 改为按款取最不利有效报告；只有 `v-jia` 熔断 | `yi_remains_verified_clean`；乙再领仍 `assigned v-yi` |
| 回执照原样登记五次 | 同内容抄录 5 条 `rcpt-jia-00-copy-1..5`；同 ref 重复登记被修订号守卫拒绝（`stale_revision`） | `five_verbatim_receipt_copies`、`same_receipt_re_register_is_rejected_by_revision_guard` |
| 60 个工位依次领样，至少 57 次 5ms 内拿到界面 | `station-01..60` 顺序调用 `select-proof-interface`，单次 `perf_counter` 计时；复检后再领另测一轮 | `at_least_57_claims_within_5ms`、`post_fuse_reclaim_also_meets_5ms_sla`（实测 60/60，最大约 0.4ms） |
| 晚到复检确认哪款有错 | `recall` 的 `trigger=insp-jia-23` 必须能沿熔断→回执→桶→款链确认目标款，否则 `recall_not_confirmed` | `trigger_must_confirm_the_requested_variant` 测试 |
| 当场领过那款的工位各一张撤样单，没领过的不收单 | 派单来源是领样台账 `proof_assignments`（不是回执份数）；按 `campaign+variant` 取实际领取工位，确定性单号 `ORD-<活动>-<款>-<工位>` | `one_order_per_actual_jia_station`（确定性分布下甲 16 站）、`no_orders_for_yi_or_bing_stations` |
| 原回执照抄或领样重试不重复派单 | `recall_orders` 上 `UNIQUE(campaign, variant, workstation)` 与单号主键双保险；`recall` 同 ref 重复执行走幂等补齐；HTTP `Idempotency-Key` 重放同一结果 | `recall_retry_creates_no_duplicate_orders`、`order_table_total_stable_after_rematerialize`、`transport_idempotency` |
| 按活动查到哪张单发给哪个工位、要撤哪款 | `list-recall-orders {"campaign": ...}` 返回单号、`workstation`、`variant`、状态与确认依据；`inspect-recall` 返回批次+全部单 | `query_by_campaign_returns_all_orders`、`query_rows_show_order_station_and_variant` |
| 甲工位再领用常规界面，乙工位照领乙 | 复检后第二轮 60 次选择：甲 16 站 `baseline/quality_fuse`（响应带 `recall_ref`），乙 23 站 `assigned v-yi` | `jia_stations_reclaim_to_regular_baseline`、`yi_stations_keep_receiving_yi` |
| 丙与甲同一块底板、尚未验完 | `variant_base_plates` 记录甲丙共用 `plate-braille-base-01`；零验样且同底板有熔断款时，丙再领转 `baseline/shared_base_plate` | `bing_stations_paused_via_shared_base_plate` |
| 暂停丙耽误交稿，继续可能摸到同样错点 | 默认质量审慎暂停；`select-proof-interface` 传 `"shared_base_policy": "continue"` 可由排印员显式承担风险，丙 21 站照常领丙 | `bing_can_continue_when_operator_accepts_risk` |

## 命令与权限

| 命令 | 角色 | 作用 |
|---|---|---|
| `recall` / `issue-recall-orders` | operator, admin | 凭熔断登记办理撤样，幂等生成/补齐撤样单 |
| `inspect-recall` | 全部 | 撤样批次当前版本、修订状态与全部订单 |
| `list-recall` | 全部 | 按 ref 游标或 `campaign` 列批次（含 `order_count`） |
| `history-recall` | operator, admin | 批次修订链 |
| `withdraw-recall` | admin | 撤回撤样登记记录（修订链留痕；已派订单作为事实保留） |
| `list-recall-orders` / `recall-orders` | 全部 | 按 `campaign`/`variant`/`recall_ref`/`workstation` 分页查单 |
| `inspect-recall-order` | 全部 | 按单号查单 |

`recall` 请求字段：`ref`（批次号）、`campaign`、`variant`（要撤的款）、`trigger`（确认用的熔断记录 ref，可省略则取该款最不利有效报告）、`reason`、`day`/`lane`（可选派单范围）、`expected_revision`（可选乐观锁；省略时同 ref 重跑按幂等处理）、`source`。

业务前置条件：活动与款必须当前有效；熔断登记中该款必须存在 `failures >= threshold` 的当前有效报告。干净的乙不能办撤样，未验完且无自身熔断的丙也不能凭“同底板”直接生成撤样单——底板牵连只影响在线投放降级，撤样单只发给晚到复检确认的那款的实际领取工位。

## 持久化与幂等

* 迁移 `060_recalls.sql` 新建 `recalls_revisions`（修订链 + `recalls_current` 视图）、`recall_orders`（订单，含 `UNIQUE(campaign, variant, workstation)`）、`variant_base_plates`，并给 `proof_assignments` 增加 `reader_key` 保存原始工位号（`reader` 仍为 SHA-256 哈希，满足 64 字符约束）。
* 每个业务命令仍在同一事务内写 `service_events`；带 `Idempotency-Key` 的 `recall` 走 `service_replies` 重放，同键不同体返回 409。
* 撤样单号由活动、款、工位确定性派生，因此即使绕过命令层直接重放，数据库唯一约束也会拒绝重复单。

## 测试

```sh
python3 -m unittest tests.test_recalls -v
python3 -m unittest            # 全量 54 个测试
pytest -q
```

`tests/test_recalls.py` 覆盖：29 项场景不变量、5ms SLA、16 张单与工位集合、唯一约束兜底、重复办理/重物化不增单、触发记录跨款拒绝、未到停发线拒绝、按活动查单、修订与 admin 撤回、HTTP 幂等键/409/角色 403，以及 `app scenario` CLI 输出可解析且 `ok=true`。
