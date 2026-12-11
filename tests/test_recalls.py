"""撤样单与甲乙丙试读场景的业务、幂等与性能契约。"""
import contextlib
import io
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from domain import fuses, recalls, scenario
from runtime import dispatch, storage
from runtime.errors import BusinessError
from tests.support import BusinessCase


class RecallScenarioTests(BusinessCase):
    kind = "campaigns"

    def setUp(self):
        super().setUp()
        self.report = scenario.replay(self.conn)
        self.r = self.report["recall"]

    def test_all_scenario_checks_pass(self):
        failed = [c for c in self.report["checks"] if not c["ok"]]
        self.assertEqual(failed, [])
        self.assertTrue(self.report["ok"])

    def test_fixture_counts_match_narrative(self):
        counts = self.report["counts"]
        self.assertEqual(counts["receipts_canonical"],
                         {"v-jia": 24, "v-yi": 24, "v-bing": 24})
        self.assertEqual(counts["receipts_canonical_total"], 72)
        self.assertEqual(counts["inspection_records"],
                         {"v-jia": 24, "v-yi": 24, "v-bing": 0})
        self.assertEqual(counts["stations"], 60)
        self.assertEqual(counts["duplicate_copies_of_jia_receipt"], 5)
        self.assertEqual(counts["jia_exposure_rows_including_copies"], 29)

    def test_latency_sla_at_least_57_of_60_under_5ms(self):
        for key in ("latency_ms", "reclaim_latency_ms"):
            stats = self.report["counts"][key]
            self.assertEqual(stats["samples"], 60)
            self.assertGreaterEqual(stats["within_5ms"], 57, key)
            self.assertLess(stats["max_ms"], 5.0, key)

    def test_recall_issues_exactly_one_order_per_jia_station(self):
        self.assertEqual(self.r["orders_total"], 16)
        self.assertEqual(self.r["created_first_run"], 16)
        self.assertEqual(self.r["existing_on_retry"], 16)
        stations = sorted(order["workstation"] for order in self.r["orders"])
        self.assertEqual(stations, self.r["jia_stations"])
        self.assertEqual(len(set(stations)), 16)
        for order in self.r["orders"]:
            self.assertEqual(order["campaign"], scenario.CAMPAIGN)
            self.assertEqual(order["variant"], "v-jia")
            self.assertEqual(order["status"], "dispatched")
            self.assertEqual(len(order["reader_hash"]), 64)
            self.assertTrue(order["ref"].startswith("ORD-"))

    def test_query_by_campaign_lists_order_station_and_variant(self):
        result = recalls.list_orders(
            self.conn, {"campaign": scenario.CAMPAIGN, "limit": 500}, "viewer",
        )
        self.assertEqual(result["total"], 16)
        self.assertEqual(result["returned"], 16)
        self.assertEqual(
            {row["ref"] for row in result["entries"]},
            {order["ref"] for order in self.r["orders"]},
        )
        one = recalls.inspect_order(self.conn, {"ref": self.r["orders"][0]["ref"]}, "viewer")
        self.assertEqual(one["workstation"], self.r["orders"][0]["workstation"])
        with self.assertRaises(BusinessError) as missing:
            recalls.inspect_order(self.conn, {"ref": "ORD-nope"}, "viewer")
        self.assertEqual(missing.exception.status, 404)

    def test_order_unique_constraint_blocks_duplicate_dispatch(self):
        order = self.r["orders"][0]
        # Same deterministic单号 cannot be inserted twice.
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                """INSERT INTO recall_orders
                   (ref, recall_ref, recall_revision, campaign, variant, workstation,
                    reader_hash, day, lane, confirmed_by, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dispatched')""",
                (order["ref"], order["recall_ref"], order["recall_revision"],
                 order["campaign"], order["variant"], order["workstation"],
                 "a" * 64, order["day"], order["lane"], order["confirmed_by"]),
            )
        # A different单号 for the same campaign+variant+station is also rejected.
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                """INSERT INTO recall_orders
                   (ref, recall_ref, recall_revision, campaign, variant, workstation,
                    reader_hash, day, lane, confirmed_by, status)
                   VALUES ('ORD-duplicate-slip', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dispatched')""",
                (order["recall_ref"], order["recall_revision"], order["campaign"],
                 order["variant"], order["workstation"], "b" * 64,
                 order["day"], order["lane"], order["confirmed_by"]),
            )

    def test_repeated_recall_and_rematerialize_never_duplicate(self):
        again = recalls.run(self.conn, dict(self.r["request"]), "operator")
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["created"], 0)
        self.assertEqual(again["total"], 16)
        recalls.materialize_orders(
            self.conn, dict(recalls.current(self.conn, scenario.RECALL_REF)),
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM recall_orders").fetchone()[0], 16,
        )

    def test_trigger_must_confirm_the_requested_variant(self):
        with self.assertRaises(BusinessError) as failure:
            recalls.run(self.conn, {
                "ref": "recall-wrong-trigger",
                "campaign": scenario.CAMPAIGN,
                "variant": "v-jia",
                "trigger": "insp-yi-00",
            }, "operator")
        self.assertEqual(failure.exception.code, "recall_not_confirmed")
        self.assertIsNone(recalls.current(self.conn, "recall-wrong-trigger"))

    def test_recall_without_stop_line_is_rejected(self):
        from domain import campaigns, variants, allocations, exposures
        campaigns.apply(self.conn,
                        {"ref": "clean-camp", "client": "校对室", "quota": 40}, "admin")
        variants.apply(self.conn, {"ref": "v-clean", "campaign_key": "clean-camp",
                                   "label": "干净款", "active": True,
                                   "campaigns": "clean-camp"}, "operator")
        allocations.apply(self.conn, {"ref": "bucket-clean", "variant_key": "v-clean",
                                      "percent": 100, "exclusive": True,
                                      "variants": "v-clean"}, "operator")
        exposures.apply(self.conn, {"ref": "show-clean", "allocation_key": "bucket-clean",
                                    "actor": "station-x", "converted": True,
                                    "allocations": "bucket-clean"}, "operator")
        fuses.apply(self.conn, {"ref": "fuse-clean", "exposure_key": "show-clean",
                                "failures": 0, "threshold": 5,
                                "exposures": "show-clean"}, "operator")
        with self.assertRaises(BusinessError) as failure:
            recalls.run(self.conn, {
                "ref": "recall-clean", "campaign": "clean-camp", "variant": "v-clean",
            }, "operator")
        self.assertEqual(failure.exception.code, "recall_not_confirmed")

        # 晚到复检把该款推到停发线后，撤样可以办理；没有工位领过则零单。
        fuses.apply(self.conn, {"ref": "fuse-clean", "expected_revision": 1,
                                "exposure_key": "show-clean", "failures": 4,
                                "threshold": 4, "exposures": "show-clean"}, "admin")
        result = recalls.run(self.conn, {
            "ref": "recall-clean", "campaign": "clean-camp", "variant": "v-clean",
            "trigger": "fuse-clean",
        }, "operator")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["created"], 0)
        inspected = recalls.inspect(self.conn, {"ref": "recall-clean"}, "viewer")
        self.assertEqual(inspected["order_count"], 0)

    def test_variant_scoped_reclaim_triage(self):
        wave2 = {row["station"]: row for row in self.report["wave2_reclaim"]}
        jia = self.r["jia_stations"]
        # 甲工位：常规基线（quality_fuse），且响应带撤样批次号。
        for station in jia:
            row = wave2[station]
            self.assertEqual(row["status"], "baseline", station)
            self.assertEqual(row["reason"], "quality_fuse", station)
            self.assertEqual(row["recall_ref"], scenario.RECALL_REF)
        # 乙工位：照常领乙。
        yi_stations = [s for s, row in wave2.items() if row["wave1_variant"] == "v-yi"]
        self.assertEqual(len(yi_stations), 23)
        for station in yi_stations:
            row = wave2[station]
            self.assertEqual((row["status"], row["variant"]), ("assigned", "v-yi"), station)
        # 丙工位：同底板未验完，默认审慎转基线。
        bing_stations = [s for s, row in wave2.items() if row["wave1_variant"] == "v-bing"]
        self.assertEqual(len(bing_stations), 21)
        for station in bing_stations:
            row = wave2[station]
            self.assertEqual(row["reason"], "shared_base_plate", station)
            self.assertEqual(row["target_variant"], "v-bing")
        self.assertEqual(self.report["bing_continue_policy"]["served_bing_stations"], 21)

    def test_recall_batch_revision_and_admin_withdraw(self):
        ref = scenario.RECALL_REF
        history = recalls.history(self.conn, {"ref": ref}, "operator")
        self.assertEqual([r["revision"] for r in history["revisions"]], [1])
        listing = recalls.available(self.conn, {"campaign": scenario.CAMPAIGN}, "viewer")
        self.assertEqual([e["ref"] for e in listing["entries"]], [ref])
        self.assertEqual(listing["entries"][0]["order_count"], 16)
        withdrawn = recalls.withdraw(self.conn, {"ref": ref, "expected_revision": 1,
                                                 "reason": "演练结束撤回登记"}, "admin")
        self.assertEqual(withdrawn["status"], "withdrawn")
        self.assertEqual(
            recalls.inspect(self.conn, {"ref": ref}, "viewer")["status"], "unavailable",
        )

    def test_cli_scenario_command_emits_verified_json(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = app.main(["scenario"])
        self.assertEqual(exit_code, 0)
        report = json.loads(buffer.getvalue())
        self.assertTrue(report["ok"])
        self.assertGreaterEqual(report["counts"]["latency_ms"]["within_5ms"], 57)
        self.assertEqual(report["recall"]["orders_total"], 16)
        self.assertTrue(report["transport_idempotency"]["ok"])


class RecallDispatchTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "scenario.sqlite3"
        with storage.transaction(self.path) as conn:
            self.report = scenario.replay(conn)
        self.body = self.report["recall"]["request"]

    def tearDown(self):
        self.directory.cleanup()

    def test_idempotency_key_replays_stored_result(self):
        key = "recall-retry-key"
        first = dispatch.invoke("recall", self.body, "operator", self.path,
                               request_key=key)
        second = dispatch.invoke("recall", self.body, "operator", self.path,
                                 request_key=key)
        self.assertEqual(first, second)
        self.assertEqual(first["total"], 16)
        self.assertEqual(first["created"], 0)

    def test_same_key_different_body_conflicts(self):
        dispatch.invoke("recall", self.body, "operator", self.path,
                        request_key="conflict-key")
        changed = {**self.body, "reason": "different payload"}
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("recall", changed, "operator", self.path,
                            request_key="conflict-key")
        self.assertEqual(failure.exception.status, 409)

    def test_role_authorization_on_recall_commands(self):
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("recall", self.body, "viewer", self.path)
        self.assertEqual(failure.exception.status, 403)
        orders = dispatch.invoke(
            "list-recall-orders", {"campaign": scenario.CAMPAIGN, "limit": 500},
            "viewer", self.path,
        )
        self.assertEqual(orders["total"], 16)
        commands = dispatch.list_for("operator")
        for name in ("recall", "inspect-recall", "history-recall",
                     "list-recall", "list-recall-orders",
                     "inspect-recall-order"):
            self.assertIn(name, commands)
        # 撤回登记与其它 withdraw-* 一样仅管理角色可用。
        self.assertIn("withdraw-recall", dispatch.list_for("admin"))
        self.assertNotIn("withdraw-recall", commands)
        self.assertNotIn("withdraw-recall", dispatch.list_for("viewer"))


if __name__ == "__main__":
    unittest.main()
