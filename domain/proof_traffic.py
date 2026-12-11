"""Choose a proof interface without double exposure within a production lane."""
from datetime import date
from hashlib import sha256
import sqlite3

from domain import allocations, campaigns, exposures, fuses, variants
from domain.contract import require_bool, require_text

SQL_ELIGIBLE = """
    SELECT a.ref FROM allocations_current AS a
    JOIN variants_current AS v ON v.ref=a.variants_ref
    WHERE v.campaigns_ref=? AND v.active=1
    ORDER BY a.exclusive DESC, a.percent DESC, a.ref
"""


def stable_bucket(campaign, consent):
    digest = sha256(f'{campaign}\0{consent}'.encode()).digest()
    return int.from_bytes(digest[:8], 'big') % 100


def failure_report(conn, campaign):
    candidates = conn.execute(
        '''SELECT f.ref FROM fuses_current AS f
        JOIN exposures_current AS e ON e.ref=f.exposures_ref
        JOIN allocations_current AS a ON a.ref=e.allocations_ref
        JOIN variants_current AS v ON v.ref=a.variants_ref
        WHERE v.campaigns_ref=? ORDER BY f.ref''', (campaign,),
    )
    report = []
    for row in candidates:
        sample = fuses.read_live(conn, row['ref'])
        if sample is None:
            continue
        report.append((sample['failures'], sample['threshold'], sample['revision']))
    return max(report, key=lambda item: (item[0] / item[1], item[2]), default=(0, 1, 0))


def assign(conn, body, role):
    campaign_key = require_text(body, 'campaign', limit=80)
    reader = require_text(body, 'reader', limit=80)
    lane = require_text(body, 'lane', limit=80)
    window = require_text(body, 'day', limit=10)
    consent = require_bool(body, 'allow_trial')
    try:
        day = date.fromisoformat(window).isoformat()
    except ValueError:
        return {'status': 'baseline', 'reason': 'invalid_production_day'}
    campaign = campaigns.read_live(conn, campaign_key)
    if campaign is None or not consent:
        return {'status': 'baseline', 'reason': 'inactive_campaign' if campaign is None else 'no_consent'}
    failures, threshold, revision = failure_report(conn, campaign_key)
    if failures >= threshold:
        return {'status': 'baseline', 'reason': 'quality_fuse', 'fuse_revision': revision}
    identity = sha256(reader.encode()).hexdigest()
    prior = conn.execute('SELECT campaign, variant FROM proof_assignments WHERE day=? AND lane=? AND reader=?',
                         (day, lane, identity)).fetchone()
    if prior and prior['campaign'] != campaign_key:
        return {'status': 'baseline', 'reason': 'mutual_exclusion'}
    if conn.execute('SELECT count(*) FROM proof_assignments WHERE campaign=? AND day=?', (campaign_key, day)).fetchone()[0] >= campaign['quota'] and not prior:
        return {'status': 'baseline', 'reason': 'daily_quota'}
    bucket = stable_bucket(campaign_key, reader)
    upper = 0
    for row in conn.execute(SQL_ELIGIBLE, (campaign_key,)):
        allocation = allocations.read_live(conn, row['ref'])
        if allocation is None:
            continue
        variant = variants.read_live(conn, allocation['variants_ref'])
        upper += allocation['percent']
        if bucket < upper:
            if prior and prior['variant'] != variant['ref']:
                return {'status': 'baseline', 'reason': 'previous_assignment_disabled'}
            conn.execute('INSERT OR IGNORE INTO proof_assignments VALUES(?,?,?,?,?)',
                         (day, lane, identity, campaign_key, variant['ref']))
            return {'status': 'assigned', 'variant': variant['ref'], 'label': variant['label'],
                    'allocation_revision': allocation['revision'], 'campaign_revision': campaign['revision'], 'bucket': bucket}
    return {'status': 'baseline', 'reason': 'holdout', 'bucket': bucket}
