"""Business and revision contract for 质量熔断."""
from domain import fuses
from runtime.errors import BusinessError
from tests.support import BusinessCase


class FusesTests(BusinessCase):
    kind = 'fuses'

    def test_seeded_record_applies_domain_rules(self):
        row = fuses.inspect(self.conn, {"ref": self.payload["ref"]}, "viewer")
        self.assertEqual(row["status"], "current")
        self.assertEqual(row["revision"], 1)
        for field, expected in {'rank': 1, 'score': 90}.items():
            self.assertEqual(row[field], expected, field)

    def test_dirty_input_domain_branch(self):
        with self.assertRaises(BusinessError) as failure:
            fuses.apply(self.conn, {**self.payload, **{'failures': 8}, "ref": "dirty"}, "operator")
        self.assertEqual(failure.exception.code, "domain_rejection")
        self.assertIsNone(fuses.current(self.conn, "dirty"))

    def test_rejects_field_of_wrong_type(self):
        payload = {**self.payload, "ref": "wrong-type", 'exposure_key': None}
        with self.assertRaises(BusinessError) as failure:
            fuses.apply(self.conn, payload, "operator")
        self.assertEqual(failure.exception.status, 400)
        self.assertIsNone(fuses.current(self.conn, "wrong-type"))

    def test_stale_editor_does_not_replace_current_revision(self):
        with self.assertRaises(BusinessError) as failure:
            fuses.apply(self.conn, self.payload, "operator")
        self.assertEqual(failure.exception.code, "stale_revision")
        self.assertEqual(fuses.current(self.conn, self.payload["ref"])["revision"], 1)

    def test_revision_chain_retains_source_and_paginates(self):
        ref = self.payload["ref"]
        row = fuses.apply(self.conn, {**self.payload, "expected_revision": 1, "source": "proof review"}, "operator")
        self.assertEqual((row["revision"], row["prior"], row["source"]), (2, 1, "proof review"))
        history = fuses.history(self.conn, {"ref": ref, "before_revision": 2, "limit": 1}, "operator")
        self.assertEqual([previous["revision"] for previous in history["revisions"]], [1])
        entries = fuses.available(self.conn, {"limit": 1}, "viewer")
        self.assertEqual(entries["after"], ref)
        self.assertFalse(fuses.available(self.conn, {"after": ref}, "viewer")["entries"])

    def test_withdrawal_closes_reference_and_erases_public_fields(self):
        ref = self.payload["ref"]
        result = fuses.withdraw(self.conn, {"ref": ref, "expected_revision": 1, "reason": "source withdrawn"}, "admin")
        self.assertEqual(result["revision"], 2)
        self.assertEqual(fuses.inspect(self.conn, {"ref": ref}, "viewer")["status"], "unavailable")
        self.assertEqual(fuses.available(self.conn, {}, "viewer")["entries"], [])
        with self.assertRaises(BusinessError) as failure:
            fuses.apply(self.conn, {**self.payload, "expected_revision": 2}, "operator")
        self.assertEqual(failure.exception.code, "withdrawn")

    def test_stale_parent_hides_derived_record(self):
        from domain import exposures
        reference = self.payload['exposures']
        exposures.withdraw(self.conn, {"ref": reference, "expected_revision": 1, "reason": "field correction"}, "admin")
        inspected = fuses.inspect(self.conn, {"ref": self.payload["ref"]}, "viewer")
        self.assertEqual(inspected, {"ref": self.payload["ref"], "revision": 1, "status": "unavailable"})
        self.assertEqual(fuses.available(self.conn, {}, "viewer")["entries"], [])

    def test_live_domain_outcome(self):
        from domain import proof_traffic

        result = proof_traffic.assign(self.conn, {'campaign': 'braille-1', 'reader': 'reader-7', 'lane': 'west-press', 'day': '2026-12-09', 'allow_trial': True}, "viewer")
        for field, expected in {'status': 'assigned', 'variant': 'v-a', 'bucket': 28}.items():
            self.assertEqual(result[field], expected, field)

    def test_live_dirty_request(self):
        from domain import proof_traffic

        result = proof_traffic.assign(self.conn, {'campaign': 'braille-1', 'reader': 'reader-7', 'lane': 'west-press', 'day': '2026-12-09', 'allow_trial': False}, "viewer")
        for field, expected in {'status': 'baseline', 'reason': 'no_consent'}.items():
            self.assertEqual(result[field], expected, field)

    def test_source_change_for_live_command(self):
        from domain import proof_traffic
        from domain.seed import MODULES, samples

        first_name = next(iter(MODULES))
        source = MODULES[first_name]
        reference = samples()[first_name]["ref"]
        source.withdraw(self.conn, {"ref": reference, "expected_revision": 1, "reason": "retracted"}, "admin")
        result = proof_traffic.assign(self.conn, {'campaign': 'braille-1', 'reader': 'reader-7', 'lane': 'west-press', 'day': '2026-12-09', 'allow_trial': True}, "viewer")
        self.assertNotEqual(result, {'status': 'assigned', 'variant': 'v-a', 'bucket': 28})
        self.assertNotEqual(result['status'], 'assigned')

    def test_persistent_assignment_blocks_competing_campaign(self):
        from domain import campaigns, proof_traffic
        body = {'campaign': 'braille-1', 'reader': 'reader-7', 'lane': 'west-press',
                'day': '2026-12-09', 'allow_trial': True}
        first = proof_traffic.assign(self.conn, body, 'viewer')
        self.assertEqual(first, proof_traffic.assign(self.conn, body, 'viewer'))
        campaigns.apply(self.conn, {'ref': 'braille-2', 'client': '校对室', 'quota': 40}, 'operator')
        other = proof_traffic.assign(self.conn, {**body, 'campaign': 'braille-2'}, 'viewer')
        self.assertEqual(other['reason'], 'mutual_exclusion')
        persisted = self.conn.execute('SELECT count(*) FROM proof_assignments').fetchone()[0]
        self.assertEqual(persisted, 1)

    def test_fuse_turns_existing_assignment_into_baseline(self):
        from domain.proof_traffic import assign
        body = {'campaign': 'braille-1', 'reader': 'reader-7', 'lane': 'west-press',
                'day': '2026-12-09', 'allow_trial': True}
        self.assertEqual(assign(self.conn, body, 'viewer')['status'], 'assigned')
        fuses.apply(self.conn, {**self.payload, 'expected_revision': 1, 'failures': 5}, 'admin')
        self.assertEqual(assign(self.conn, body, 'viewer')['reason'], 'quality_fuse')
