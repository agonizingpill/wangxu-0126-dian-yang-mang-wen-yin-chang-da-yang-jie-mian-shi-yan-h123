# 请求字段和参照关系

- `campaign` 读取 client, quota，关联 无外部记录。示例请求 `{"ref": "braille-1", "client": "纸墨所", "quota": 160}`。
- `variant` 读取 campaign_key, label, active，关联 campaigns。示例请求 `{"ref": "v-a", "campaign_key": "braille-1", "label": "凸点提示", "active": true, "campaigns": "braille-1"}`。
- `allocation` 读取 variant_key, percent, exclusive，关联 variants。示例请求 `{"ref": "bucket-a", "variant_key": "v-a", "percent": 50, "exclusive": true, "variants": "v-a"}`。
- `exposure` 读取 allocation_key, actor, converted，关联 allocations。示例请求 `{"ref": "show-1", "allocation_key": "bucket-a", "actor": "a-17", "converted": true, "allocations": "bucket-a"}`。
- `fuse` 读取 exposure_key, failures, threshold，关联 exposures。示例请求 `{"ref": "fuse-1", "exposure_key": "show-1", "failures": 1, "threshold": 5, "exposures": "show-1"}`。
