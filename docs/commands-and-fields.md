# 请求字段和参照关系

- `campaign` 读取 client, quota，关联 无外部记录。示例请求 `{"ref": "braille-1", "client": "纸墨所", "quota": 160}`。
- `variant` 读取 campaign_key, label, active，关联 campaigns。示例请求 `{"ref": "v-a", "campaign_key": "braille-1", "label": "凸点提示", "active": true, "campaigns": "braille-1"}`。
- `allocation` 读取 variant_key, percent, exclusive，关联 variants。示例请求 `{"ref": "bucket-a", "variant_key": "v-a", "percent": 50, "exclusive": true, "variants": "v-a"}`。
- `exposure` 读取 allocation_key, actor, converted，关联 allocations。示例请求 `{"ref": "show-1", "allocation_key": "bucket-a", "actor": "a-17", "converted": true, "allocations": "bucket-a"}`。
- `fuse` 读取 exposure_key, failures, threshold，关联 exposures。示例请求 `{"ref": "fuse-1", "exposure_key": "show-1", "failures": 1, "threshold": 5, "exposures": "show-1"}`。
- `recall` 读取 ref, campaign, variant, trigger, reason，关联 campaigns/variants 与质量熔断登记，并按领样台账生成撤样单。示例请求 `{"ref": "recall-jia-20261211", "campaign": "trial-read-20261211", "variant": "v-jia", "trigger": "insp-jia-23", "day": "2026-12-11", "lane": "main-press"}`。
- `list-recall-orders` 读取 campaign, variant, recall_ref, workstation, after, limit；返回 `entries`（每张单的 `ref` 单号、`workstation` 工位、`variant` 要撤的款、`status`、`confirmed_by`）与 `total`。示例请求 `{"campaign": "trial-read-20261211", "limit": 500}`。
- `select-proof-interface` 读取 campaign, reader, lane, day, allow_trial，可选 `shared_base_policy`（`pause` 默认 / `continue`）。熔断按款隔离：停发款返回 `baseline/quality_fuse`，同底板未验完款返回 `baseline/shared_base_plate`，验清款正常 `assigned`。
- `scenario` 不是业务命令而是 CLI 重放入口：`python3 -m app scenario` 在临时库重放甲乙丙事件并输出逐项核验 JSON；详见 [撤样操作](recall.md)。
