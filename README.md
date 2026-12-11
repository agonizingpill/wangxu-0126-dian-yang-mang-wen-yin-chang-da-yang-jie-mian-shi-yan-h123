# 点样 · 盲文印厂打样界面实验

盲文打样确认流程曝光 → 按合同互斥且故障降级的打样界面决定

## 工作台命令

| 操作 | HTTP / CLI 命令 | 主输入 | 结果字段 |
|---|---|---|---|
| 打样活动 | `campaign` | client, quota | rank, score |
| 界面方案 | `variant` | campaign_key, label, active | rank, score |
| 分流桶 | `allocation` | variant_key, percent, exclusive | rank, score |
| 曝光回执 | `exposure` | allocation_key, actor, converted | rank, score |
| 质量熔断 | `fuse` | exposure_key, failures, threshold | rank, score |
| 撤样登记 | `recall` | ref, campaign, variant, trigger | orders, created, existing |
| 撤样单查询 | `list-recall-orders` | campaign, variant, workstation | entries（单号/工位/撤款）, total |

首次启动需要 Python 3.11.2，无需安装依赖。数据库默认写到 `data/service.sqlite3`。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app scenario
python3 -m app commands --role operator
python3 -m app call inspect-fuse --body '{"ref": "fuse-1"}' 
python3 -m unittest
pytest -q
docker compose up -d --build --wait
```

`python3 -m app scenario` 在一次性临时库中确定性重放“甲乙丙三款试读”：三款各 24 份曝光回执、甲乙各 24 份验样记录、60 个工位依次领样（报告每次决策耗时，要求至少 57 次在 5 毫秒内）、甲的晚到复检以 4/4 到达停发线、同一份甲回执照抄登记五次，然后按实际领样台账为每位领到甲的工位生成一张撤样单（本例 16 张），并校验重复抄录、领样重试与重复派单均不产生新单。JSON 报告中的 `checks` 逐项给出预期与实际，任一不变量失败时命令以状态码 2 退出。

HTTP 的 `POST /session` 接收 `role` 与 `password`，业务指令由 `POST /commands/<命令>` 执行。观测、操作、管理角色的本地开发密码依次为 `viewer-demo`、`operator-demo`、`admin-demo`。

每个业务命令都有 `inspect-`、`history-`、`withdraw-` 和 `list-` 对应入口。首次登记使用 0 版；更新携带 `expected_revision`。查询会逐层核对发布或撤回记录。只有管理角色可撤回记录，历史读取限于操作和管理角色。

运行说明见 [HTTP 命令](docs/http.md)、[持久化](docs/persistence.md)、[业务操作](docs/workflow.md)。采用 MIT 许可证。


## 在线接口

稳定哈希映射读者，投放登记表按生产线、生产日和读者固定互斥范围。撤销同意或日限额先于投放；熔断判定按界面方案（款）隔离——同一场活动里某款的当前有效故障报告达到阈值时，只有该款的工位再领转常规基线（`reason: quality_fuse`），验清的姊妹款照常投放。尚未验完且与停发款共用同一块底板的款，按质量审慎策略一并转基线（`reason: shared_base_plate`），调用方可传 `shared_base_policy: "continue"` 显式接受风险继续试用。

```sh
python3 -m app call select-proof-interface --body '{"campaign": "braille-1", "reader": "reader-7", "lane": "west-press", "day": "2026-12-09", "allow_trial": true}'
```

确认数据的在线传播时，查询 `inspect-fuse` 可读取持久化回执。

## 撤样（recall）

晚到的复检记录经 `fuse` 登记把某款推到停发线后，排印员以 operator（或 admin）身份调用 `recall`：

```sh
python3 -m app call recall --role operator --request-key recall-jia-1 \
  --body '{"ref": "recall-jia-20261211", "campaign": "trial-read-20261211", "variant": "v-jia", "trigger": "insp-jia-23", "day": "2026-12-11", "lane": "main-press"}'
python3 -m app call list-recall-orders --role viewer \
  --body '{"campaign": "trial-read-20261211", "limit": 500}'
```

派单以 `proof_assignments` 领样台账为准：当场实际领到撤样款的工位各得一张确定性单号的撤样单（`ORD-<活动>-<款>-<工位>`），没领过的工位不收单；`(campaign, variant, workstation)` 唯一约束与确定性单号保证回执照抄、领样重试和重复调用都不重复派单。`list-recall-orders` 可按活动（或款、批次、工位）查到每张单发给了哪个工位、要撤哪款；`inspect-recall` 返回批次及其全部订单，`history-recall` 读修订链，`withdraw-recall` 仅 admin 可撤回登记。完整叙事映射与核验见 [撤样操作](docs/recall.md)。
