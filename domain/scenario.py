"""同一场试读 · 甲乙丙三款打样界面的撤样全流程确定性重放。

数据规模与叙事逐字对应：

* 甲/乙/丙三款各 24 份曝光回执（共 72）；
* 甲、乙各 24 份验样（质量熔断）记录，丙尚未验完（0 份）；
* 60 个工位依次领样，记录每次界面决策耗时，要求至少 57 次在 5 毫秒内；
* 甲的第 24 份验样是晚到的复检：4 个错点、阈值 4，到达停发线；
* 甲的一份回执被照原样登记五次（5 条同内容抄录）；
* 撤样单只发给第一波实际领到甲的工位，一工位一张，重试不重复派单；
* 复检后再领：甲工位转常规基线，乙工位照领乙，丙因与甲同底板且未验完
  被审慎转基线（``shared_base_policy='continue'`` 可放行）。

``python3 -m app scenario`` 在一次性临时库中重放并打印 JSON 核验报告。
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from runtime import dispatch, storage
from runtime.errors import BusinessError
from domain import (
    campaigns,
    exposures,
    fuses,
    allocations,
    recalls,
    variants,
    proof_traffic,
)

CAMPAIGN = "trial-read-20261211"
CLIENT = "纸墨所·同场试读印厂"
DAY = "2026-12-11"
LANE = "main-press"
STATIONS = [f"station-{index:02d}" for index in range(1, 61)]

RECEIPTS_PER_VARIANT = 24
INSPECTIONS_JIA_YI = 24
DUP_COPIES = 5
LATENCY_LIMIT_MS = 5.0
LATENCY_REQUIRED_OK = 57
JIA_FAILURES = 4
STOP_THRESHOLD = 4
CLEAN_THRESHOLD = 5

# percent 决定稳定哈希桶的累计区间；顺序按 exclusive DESC、percent DESC、ref。
VARIANTS = [
    {"key": "jia", "ref": "v-jia", "name": "甲", "label": "甲款打样界面",
     "percent": 40, "base_plate": "plate-braille-base-01", "faulty": True},
    {"key": "yi", "ref": "v-yi", "name": "乙", "label": "乙款打样界面",
     "percent": 35, "base_plate": "plate-yi-independent", "faulty": False},
    {"key": "bing", "ref": "v-bing", "name": "丙", "label": "丙款打样界面",
     "percent": 25, "base_plate": "plate-braille-base-01", "faulty": False},
]
BY_REF = {item["ref"]: item for item in VARIANTS}
LATE_RECHECK_REF = "insp-jia-23"
RECALL_REF = "recall-jia-20261211"


def _latency_stats(samples_ms):
    ordered = sorted(samples_ms)
    count = len(ordered)
    return {
        "samples": count,
        "within_5ms": sum(1 for value in ordered if value < LATENCY_LIMIT_MS),
        "required_within_5ms": LATENCY_REQUIRED_OK,
        "min_ms": round(ordered[0], 4) if ordered else None,
        "median_ms": round(ordered[count // 2], 4) if ordered else None,
        "p95_ms": round(ordered[min(count - 1, int(round(0.95 * (count - 1))))], 4)
        if ordered else None,
        "max_ms": round(ordered[-1], 4) if ordered else None,
    }


def _count_sql(conn, sql, args=()):
    return conn.execute(sql, args).fetchone()[0]


def replay(conn):
    """Run the whole event on an open connection and return a verifiable report."""
    checks = []

    def check(name, expected, actual, ok=None):
        passed = (expected == actual) if ok is None else bool(ok)
        checks.append({"name": name, "expected": expected,
                       "actual": actual, "ok": passed})
        return passed

    # ---- 0. 活动、三款界面、分流桶与底板关系 ---------------------------------
    campaigns.apply(
        conn, {"ref": CAMPAIGN, "client": CLIENT, "quota": 160}, "operator",
    )
    for item in VARIANTS:
        variants.apply(conn, {
            "ref": item["ref"],
            "campaign_key": CAMPAIGN,
            "label": item["label"],
            "active": True,
            "campaigns": CAMPAIGN,
        }, "operator")
        proof_traffic.bind_base_plate(conn, CAMPAIGN, item["ref"], item["base_plate"])
        allocations.apply(conn, {
            "ref": f"bucket-{item['key']}",
            "variant_key": item["ref"],
            "percent": item["percent"],
            "exclusive": True,
            "variants": item["ref"],
        }, "operator")

    live_variants = [
        row["ref"] for row in conn.execute(
            "SELECT ref FROM variants_current WHERE campaigns_ref=? AND withdrawn=0 ORDER BY ref",
            (CAMPAIGN,),
        )
    ]
    check("three_proof_variants",
          sorted(item["ref"] for item in VARIANTS), live_variants)

    # ---- 1. 三款各 24 份曝光回执（共 72） -----------------------------------
    for item in VARIANTS:
        for index in range(RECEIPTS_PER_VARIANT):
            exposures.apply(conn, {
                "ref": f"rcpt-{item['key']}-{index:02d}",
                "allocation_key": f"bucket-{item['key']}",
                "actor": f"receipt-{item['key']}-{index:02d}",
                "converted": True,
                "allocations": f"bucket-{item['key']}",
            }, "operator")

    receipt_counts = {
        row["variant"]: row["n"]
        for row in conn.execute(
            """SELECT v.ref AS variant, count(*) AS n
               FROM exposures_current e
               JOIN allocations_current a
                 ON a.ref=e.allocations_ref AND a.revision=e.allocations_revision
               JOIN variants_current v
                 ON v.ref=a.variants_ref AND v.revision=a.variants_revision
               WHERE v.campaigns_ref=? AND e.withdrawn=0
                 AND e.ref NOT LIKE '%-copy-%'
               GROUP BY v.ref""",
            (CAMPAIGN,),
        )
    }
    check("24_exposure_receipts_per_variant",
          {item["ref"]: 24 for item in VARIANTS}, receipt_counts)
    canonical_total = sum(receipt_counts.values())
    check("72_canonical_receipts_total", 72, canonical_total)

    # ---- 2. 甲乙各 24 份验样记录；甲前 23 份全清，第 24 份是晚到复检 --------
    for index in range(INSPECTIONS_JIA_YI):
        fuses.apply(conn, {
            "ref": f"insp-yi-{index:02d}",
            "exposure_key": f"rcpt-yi-{index:02d}",
            "failures": 0,
            "threshold": CLEAN_THRESHOLD,
            "exposures": f"rcpt-yi-{index:02d}",
        }, "operator")
    for index in range(INSPECTIONS_JIA_YI - 1):
        fuses.apply(conn, {
            "ref": f"insp-jia-{index:02d}",
            "exposure_key": f"rcpt-jia-{index:02d}",
            "failures": 0,
            "threshold": CLEAN_THRESHOLD,
            "exposures": f"rcpt-jia-{index:02d}",
        }, "operator")

    # ---- 3. 60 个工位依次领样（晚到复检到达之前，甲尚未熔断） ---------------
    claim_rows = []
    wave1_latencies = []
    wave1_variant = {}
    for station in STATIONS:
        body = {
            "campaign": CAMPAIGN, "reader": station, "lane": LANE,
            "day": DAY, "allow_trial": True,
        }
        started = time.perf_counter()
        result = proof_traffic.assign(conn, body, "operator")
        elapsed_ms = (time.perf_counter() - started) * 1000
        wave1_latencies.append(elapsed_ms)
        claim_rows.append({
            "station": station,
            "latency_ms": round(elapsed_ms, 4),
            "status": result.get("status"),
            "variant": result.get("variant"),
            "reason": result.get("reason"),
            "bucket": result.get("bucket"),
        })
        wave1_variant[station] = result.get("variant")

    latency_stats = _latency_stats(wave1_latencies)
    check("60_stations_claimed_in_sequence", 60, len(claim_rows))
    check("at_least_57_claims_within_5ms", LATENCY_REQUIRED_OK,
          latency_stats["within_5ms"],
          ok=latency_stats["within_5ms"] >= LATENCY_REQUIRED_OK)
    wave1_distribution = {}
    for variant_ref in wave1_variant.values():
        wave1_distribution[variant_ref] = wave1_distribution.get(variant_ref, 0) + 1
    check("wave1_all_claims_assigned", 60,
          sum(1 for row in claim_rows if row["status"] == "assigned"))
    # 确定性哈希 + 40/35/25 权重下的固定分布（回归锚点）。
    check("wave1_deterministic_distribution",
          {"v-jia": 16, "v-yi": 23, "v-bing": 21}, wave1_distribution)

    jia_stations = sorted(s for s, v in wave1_variant.items() if v == "v-jia")
    yi_stations = sorted(s for s, v in wave1_variant.items() if v == "v-yi")
    bing_stations = sorted(s for s, v in wave1_variant.items() if v == "v-bing")

    # ---- 4. 晚到的复检记录确认甲有错：4/4 到达停发线 -------------------------
    late = fuses.apply(conn, {
        "ref": LATE_RECHECK_REF,
        "exposure_key": "rcpt-jia-23",
        "failures": JIA_FAILURES,
        "threshold": STOP_THRESHOLD,
        "exposures": "rcpt-jia-23",
        "source": "late-recheck-shift",
    }, "operator")
    quality = proof_traffic.variant_quality(conn, CAMPAIGN)
    check("late_recheck_confirms_jia_at_stop_line",
          {"variant": "v-jia", "failures": 4, "threshold": 4, "open": True},
          {"variant": "v-jia",
           "failures": quality["v-jia"]["failures"],
           "threshold": quality["v-jia"]["threshold"],
           "open": quality["v-jia"]["open"]})
    check("yi_remains_verified_clean", False, quality["v-yi"]["open"])
    coarse_failures, coarse_threshold, _ = proof_traffic.failure_report(conn, CAMPAIGN)
    # 事故现场的旧逻辑取活动内最不利报告一刀切：甲 4/4 会让验清的乙也领不到。
    check("old_campaign_wide_fuse_also_blocked_clean_yi",
          {"coarse_open": True, "yi_variant_open": False},
          {"coarse_open": coarse_failures >= coarse_threshold,
           "yi_variant_open": quality["v-yi"]["open"]})
    inspection_counts = {
        item["ref"]: _count_sql(
            conn,
            """SELECT count(*) FROM fuses_current f
               JOIN exposures_current e
                 ON e.ref=f.exposures_ref AND e.revision=f.exposures_revision AND e.withdrawn=0
               JOIN allocations_current a
                 ON a.ref=e.allocations_ref AND a.revision=e.allocations_revision AND a.withdrawn=0
               JOIN variants_current v
                 ON v.ref=a.variants_ref AND v.revision=a.variants_revision AND v.withdrawn=0
               WHERE v.campaigns_ref=? AND v.ref=?""",
            (CAMPAIGN, item["ref"]),
        )
        for item in VARIANTS
    }
    check("inspection_records_24_24_0",
          {"v-jia": 24, "v-yi": 24, "v-bing": 0}, inspection_counts)

    # ---- 5. 交班员把甲的同一份曝光回执照原样登记五次 -------------------------
    copy_refs = []
    for index in range(1, DUP_COPIES + 1):
        copy_ref = f"rcpt-jia-00-copy-{index}"
        exposures.apply(conn, {
            "ref": copy_ref,
            "allocation_key": "bucket-jia",
            "actor": "receipt-jia-00",
            "converted": True,
            "allocations": "bucket-jia",
        }, "operator")
        copy_refs.append(copy_ref)
    jia_rows_incl_copies = _count_sql(
        conn,
        """SELECT count(*) FROM exposures_current e
           JOIN allocations_current a
             ON a.ref=e.allocations_ref AND a.revision=e.allocations_revision
           JOIN variants_current v
             ON v.ref=a.variants_ref AND v.revision=a.variants_revision
           WHERE v.campaigns_ref=? AND v.ref='v-jia' AND e.withdrawn=0""",
        (CAMPAIGN,),
    )
    check("five_verbatim_receipt_copies", DUP_COPIES, len(copy_refs))
    check("jia_exposure_rows_24_originals_plus_5_copies", 29, jia_rows_incl_copies)

    reregister_rejected = False
    reregister_code = None
    try:
        exposures.apply(conn, {
            "ref": "rcpt-jia-00",
            "allocation_key": "bucket-jia",
            "actor": "receipt-jia-00",
            "converted": True,
            "allocations": "bucket-jia",
        }, "operator")
    except BusinessError as error:
        reregister_rejected = True
        reregister_code = error.code
    check("same_receipt_re_register_is_rejected_by_revision_guard",
          "stale_revision", reregister_code, ok=reregister_rejected and reregister_code == "stale_revision")

    # ---- 6. 排印员按熔断登记办撤样：按实际领过甲的工位逐张派单 ---------------
    recall_request = {
        "ref": RECALL_REF,
        "campaign": CAMPAIGN,
        "variant": "v-jia",
        "trigger": LATE_RECHECK_REF,
        "reason": "晚到复检确认甲款四处错点并到达停发线，对当场领取甲款的工位派发撤样单",
        "day": DAY,
        "lane": LANE,
    }
    recall_first = recalls.run(conn, recall_request, "operator")
    recall_retry = recalls.run(conn, dict(recall_request), "operator")
    orders = recall_first["orders"]
    order_stations = sorted(order["workstation"] for order in orders)
    check("one_order_per_actual_jia_station", len(jia_stations), len(orders))
    check("order_workstations_match_jia_claim_ledger", jia_stations, order_stations)
    check("every_order_targets_jia", ["v-jia"],
          sorted({order["variant"] for order in orders}))
    check("no_orders_for_yi_or_bing_stations", 0,
          sum(1 for order in orders
              if order["workstation"] in set(yi_stations + bing_stations)))
    check("recall_retry_creates_no_duplicate_orders",
          {"created": 0, "existing": len(jia_stations), "total": len(jia_stations)},
          {"created": recall_retry["created"],
           "existing": recall_retry["existing"],
           "total": recall_retry["total"]})
    ref_before = [order["ref"] for order in orders]
    ref_after_retry = [order["ref"] for order in recall_retry["orders"]]
    check("order_numbers_are_deterministic", ref_before, ref_after_retry)
    for station in jia_stations:
        expected_ref = recalls.order_ref_for(CAMPAIGN, "v-jia", station)
        if expected_ref not in ref_before:
            check(f"deterministic_ref_{station}", expected_ref, "missing", ok=False)
            break
    else:
        check("deterministic_order_refs_for_all_stations", True, True)

    # 按活动查询：哪张单发给哪个工位、要撤哪款。
    queried = recalls.list_orders(
        conn, {"campaign": CAMPAIGN, "limit": 500}, "viewer",
    )
    check("query_by_campaign_returns_all_orders", len(orders), queried["total"])
    query_complete = all(
        row["ref"] and row["workstation"] and row["variant"] == "v-jia"
        and row["status"] == "dispatched"
        for row in queried["entries"]
    )
    check("query_rows_show_order_station_and_variant", True, query_complete)

    # 重复执行派单（模拟派单重试）后总数仍不变。
    recalls.materialize_orders(conn, dict(recalls.current(conn, RECALL_REF)))
    final_order_count = _count_sql(
        conn, "SELECT count(*) FROM recall_orders WHERE campaign=?", (CAMPAIGN,),
    )
    check("order_table_total_stable_after_rematerialize", len(jia_stations), final_order_count)

    # ---- 7. 复检后的再领分流：甲→常规基线，乙照领乙，丙按同底板审慎暂停 ------
    wave2 = []
    wave2_latencies = []
    for station in STATIONS:
        body = {
            "campaign": CAMPAIGN, "reader": station, "lane": LANE,
            "day": DAY, "allow_trial": True,
        }
        started = time.perf_counter()
        result = proof_traffic.assign(conn, body, "operator")
        wave2_latencies.append((time.perf_counter() - started) * 1000)
        wave2.append({
            "station": station,
            "wave1_variant": wave1_variant[station],
            "status": result.get("status"),
            "variant": result.get("variant"),
            "reason": result.get("reason"),
            "target_variant": result.get("target_variant"),
            "recall_ref": result.get("recall_ref"),
        })

    jia_reclaim = [row for row in wave2 if row["wave1_variant"] == "v-jia"]
    yi_reclaim = [row for row in wave2 if row["wave1_variant"] == "v-yi"]
    bing_reclaim = [row for row in wave2 if row["wave1_variant"] == "v-bing"]
    check("jia_stations_reclaim_to_regular_baseline", len(jia_stations),
          sum(1 for row in jia_reclaim
              if row["status"] == "baseline" and row["reason"] == "quality_fuse"))
    check("jia_reclaim_responses_carry_recall_ref", [RECALL_REF],
          sorted({row["recall_ref"] for row in jia_reclaim}))
    check("yi_stations_keep_receiving_yi", len(yi_stations),
          sum(1 for row in yi_reclaim
              if row["status"] == "assigned" and row["variant"] == "v-yi"))
    check("bing_stations_paused_via_shared_base_plate", len(bing_stations),
          sum(1 for row in bing_reclaim
              if row["status"] == "baseline"
              and row["reason"] == "shared_base_plate"
              and row["target_variant"] == "v-bing"))

    # 丙的人工取舍通道：显式 continue 时当天交稿优先，丙工位照常领丙。
    bing_continue = []
    for station in bing_stations:
        result = proof_traffic.assign(conn, {
            "campaign": CAMPAIGN, "reader": station, "lane": LANE,
            "day": DAY, "allow_trial": True, "shared_base_policy": "continue",
        }, "operator")
        bing_continue.append(result)
    check("bing_can_continue_when_operator_accepts_risk", len(bing_stations),
          sum(1 for result in bing_continue
              if result["status"] == "assigned" and result["variant"] == "v-bing"))
    bing_continue_served = sum(
        1 for result in bing_continue
        if result.get("status") == "assigned" and result.get("variant") == "v-bing"
    )

    reclaim_stats = _latency_stats(wave2_latencies)
    check("post_fuse_reclaim_also_meets_5ms_sla", LATENCY_REQUIRED_OK,
          reclaim_stats["within_5ms"],
          ok=reclaim_stats["within_5ms"] >= LATENCY_REQUIRED_OK)

    report = {
        "ok": all(check_item["ok"] for check_item in checks),
        "campaign": CAMPAIGN,
        "client": CLIENT,
        "day": DAY,
        "lane": LANE,
        "variants": [
            {
                "ref": item["ref"],
                "name": item["name"],
                "label": item["label"],
                "percent": item["percent"],
                "base_plate": item["base_plate"],
                "receipts": RECEIPTS_PER_VARIANT,
                "inspection_records": inspection_counts.get(item["ref"], 0),
                "open": bool(quality.get(item["ref"], {}).get("open")),
                "worst_failures": quality.get(item["ref"], {}).get("failures", 0),
                "threshold": quality.get(item["ref"], {}).get("threshold", None),
                "reports": quality.get(item["ref"], {}).get("reports", 0),
                "action": (
                    "recall_orders_and_baseline_on_reclaim" if item["ref"] == "v-jia"
                    else "keep_serving_clean" if item["ref"] == "v-yi"
                    else "pause_to_baseline_shared_base_plate"
                ),
            }
            for item in VARIANTS
        ],
        "counts": {
            "receipts_canonical": receipt_counts,
            "receipts_canonical_total": canonical_total,
            "duplicate_copies_of_jia_receipt": DUP_COPIES,
            "jia_exposure_rows_including_copies": jia_rows_incl_copies,
            "inspection_records": inspection_counts,
            "stations": len(STATIONS),
            "wave1_distribution": wave1_distribution,
            "latency_ms": latency_stats,
            "reclaim_latency_ms": reclaim_stats,
        },
        "duplicate_registration": {
            "source_receipt": "rcpt-jia-00",
            "copies": copy_refs,
            "same_ref_reregister_rejected": reregister_rejected,
            "rejection_code": reregister_code,
        },
        "coarse_campaign_fuse_incident": {
            "rule": "campaign_wide_worst_report",
            "failures": coarse_failures,
            "threshold": coarse_threshold,
            "would_block_every_variant": coarse_failures >= coarse_threshold,
            "resolution": "variant_scoped_fuse",
        },
        "late_recheck": late,
        "recall": {
            "request": recall_request,
            "ref": RECALL_REF,
            "campaign": CAMPAIGN,
            "variant": "v-jia",
            "confirmed_by": LATE_RECHECK_REF,
            "orders_total": len(orders),
            "created_first_run": recall_first["created"],
            "existing_on_retry": recall_retry["existing"],
            "jia_stations": jia_stations,
            "orders": orders,
        },
        "wave2_reclaim": wave2,
        "bing_continue_policy": {
            "policy": "continue",
            "served_bing_stations": bing_continue_served,
        },
        "checks": checks,
    }
    return report


def transport_idempotency(path, report):
    """Exercise the HTTP/CLI Idempotency-Key replay path against the file store."""
    body = report["recall"]["request"]
    key = "scenario-recall-idempotency-key"
    first = dispatch.invoke("recall", body, "operator", str(path), request_key=key)
    second = dispatch.invoke("recall", body, "operator", str(path), request_key=key)
    third = dispatch.invoke(
        "recall", body, "operator", str(path),
        request_key="scenario-recall-retry-key",
    )
    with storage.transaction(path, write=False) as conn:
        order_total = conn.execute("SELECT count(*) FROM recall_orders").fetchone()[0]
    ok = (
        first == second
        and third["total"] == report["recall"]["orders_total"]
        and third["created"] == 0
        and order_total == report["recall"]["orders_total"]
    )
    return {
        "ok": ok,
        "same_key_replay_identical": first == second,
        "new_key_retry_created": third["created"],
        "new_key_retry_existing": third["existing"],
        "order_total": order_total,
    }


def run(database=None):
    """Replay in a disposable store by default, or into ``database`` when given."""
    if database is None:
        with TemporaryDirectory(prefix="proof-scenario-") as directory:
            path = Path(directory) / "scenario.sqlite3"
            with storage.transaction(path) as conn:
                report = replay(conn)
            if not report["ok"]:
                failed = [c["name"] for c in report["checks"] if not c["ok"]]
                raise BusinessError(
                    f"Scenario invariants failed: {', '.join(failed)}",
                    code="scenario_mismatch",
                )
            report["transport_idempotency"] = transport_idempotency(path, report)
            report["ok"] = report["ok"] and report["transport_idempotency"]["ok"]
            return report
    path = Path(database)
    with storage.transaction(path) as conn:
        report = replay(conn)
    if not report["ok"]:
        failed = [c["name"] for c in report["checks"] if not c["ok"]]
        raise BusinessError(
            f"Scenario invariants failed: {', '.join(failed)}",
            code="scenario_mismatch",
        )
    report["transport_idempotency"] = transport_idempotency(path, report)
    report["ok"] = report["ok"] and report["transport_idempotency"]["ok"]
    return report
