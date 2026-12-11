"""Choose a proof interface without double exposure within a production lane.

熔断按“界面方案（款）”隔离：同一场试读里只有达到停发线的款转常规基线，
验清的姊妹款照常投放。尚未验完且与停发款共用同一块底板的款，按质量审慎
策略一并转基线；调用方可用 ``shared_base_policy="continue"`` 显式放行。
"""
from datetime import date
from hashlib import sha256
import sqlite3

from domain import allocations, campaigns, variants
from domain.contract import require_bool, require_text
from runtime.errors import BusinessError

SQL_ELIGIBLE = """
    SELECT a.ref FROM allocations_current AS a
    JOIN variants_current AS v ON v.ref=a.variants_ref
    WHERE v.campaigns_ref=? AND v.active=1
    ORDER BY a.exclusive DESC, a.percent DESC, a.ref
"""

# 一条 SQL 取齐活动下所有“当前有效”的熔断验样报告，沿修订链逐环核对，
# 与 fuses.read_live 的父记录有效性语义保持一致（被撤回/更新的链不参与）。
SQL_FUSE_REPORTS = """
    SELECT v.ref AS variant,
           f.ref AS fuse_ref,
           f.revision AS fuse_revision,
           f.failures AS failures,
           f.threshold AS threshold
    FROM variants_current AS v
    JOIN allocations_current AS a
      ON a.variants_ref = v.ref
     AND a.variants_revision = v.revision
     AND a.withdrawn = 0
    JOIN exposures_current AS e
      ON e.allocations_ref = a.ref
     AND e.allocations_revision = a.revision
     AND e.withdrawn = 0
    JOIN fuses_current AS f
      ON f.exposures_ref = e.ref
     AND f.exposures_revision = e.revision
     AND f.withdrawn = 0
    WHERE v.campaigns_ref = ? AND v.withdrawn = 0
"""


def stable_bucket(campaign, consent):
    digest = sha256(f'{campaign}\0{consent}'.encode()).digest()
    return int.from_bytes(digest[:8], 'big') % 100


def variant_quality(conn, campaign):
    """Return the worst live fuse report per variant.

    ``open`` means failures reached the stop line (``failures >= threshold``).
    ``reports`` counts the live inspection records behind the verdict.
    """
    quality = {}
    for row in conn.execute(SQL_FUSE_REPORTS, (campaign,)):
        current = quality.get(row["variant"])
        candidate = {
            'failures': row["failures"],
            'threshold': row["threshold"],
            'revision': row["fuse_revision"],
            'fuse_ref': row["fuse_ref"],
            'reports': 1,
            'open': row["failures"] >= row["threshold"],
        }
        if current is None:
            quality[row["variant"]] = candidate
            continue
        current["reports"] += 1
        worse = (
            row["failures"] / row["threshold"],
            row["fuse_revision"],
        ) > (
            current["failures"] / current["threshold"],
            current["revision"],
        )
        if worse:
            current.update({
                key: candidate[key]
                for key in ('failures', 'threshold', 'revision', 'fuse_ref', 'open')
            })
    return quality


def failure_report(conn, campaign):
    """Campaign-worst fuse tuple, retained for callers of the old coarse rule."""
    quality = variant_quality(conn, campaign)
    if not quality:
        return (0, 1, 0)
    worst = max(
        quality.values(),
        key=lambda item: (item['failures'] / item['threshold'], item['revision']),
    )
    return (worst['failures'], worst['threshold'], worst['revision'])


def bind_base_plate(conn, campaign_key, variant_ref, base_plate):
    """Record that variants of one campaign share a press base plate."""
    plate = require_text({'base_plate': base_plate}, 'base_plate', limit=120)
    conn.execute(
        """INSERT INTO variant_base_plates(campaign, variant, base_plate)
           VALUES (?, ?, ?)
           ON CONFLICT(campaign, variant) DO UPDATE SET
               base_plate=excluded.base_plate, updated_at=CURRENT_TIMESTAMP""",
        (campaign_key, variant_ref, plate),
    )


def base_plate_map(conn, campaign_key):
    return {
        row["variant"]: row["base_plate"]
        for row in conn.execute(
            "SELECT variant, base_plate FROM variant_base_plates WHERE campaign=?",
            (campaign_key,),
        )
    }


def shared_plate_pauses(conn, campaign_key, quality, policy):
    """Unverified variants sharing a plate with an open-fuse variant are paused."""
    if policy != 'pause':
        return {}
    plates = base_plate_map(conn, campaign_key)
    open_plates = {
        plate for variant, plate in plates.items()
        if quality.get(variant, {}).get('open')
    }
    pauses = {}
    for variant, plate in plates.items():
        verdict = quality.get(variant)
        if verdict is not None and verdict.get('open'):
            continue
        if plate not in open_plates:
            continue
        # 已有自己的有效验样记录且未到线，说明该款已验清（如乙），不被底板牵连。
        if verdict is not None and verdict.get('reports', 0) > 0:
            continue
        peer = next(
            (other for other, other_plate in plates.items()
             if other_plate == plate and quality.get(other, {}).get('open')),
            None,
        )
        pauses[variant] = {'base_plate': plate, 'shared_with': peer}
    return pauses


def active_recall_ref(conn, campaign_key, variant_ref):
    """Link a degraded re-claim to the dispatched recall batch, when one exists."""
    try:
        row = conn.execute(
            """SELECT ref FROM recalls_current
               WHERE campaign=? AND variant=? AND withdrawn=0
               ORDER BY revision DESC LIMIT 1""",
            (campaign_key, variant_ref),
        ).fetchone()
    except sqlite3.Error:
        return None
    return row["ref"] if row else None


def assign(conn, body, role):
    campaign_key = require_text(body, 'campaign', limit=80)
    reader = require_text(body, 'reader', limit=80)
    lane = require_text(body, 'lane', limit=80)
    window = require_text(body, 'day', limit=10)
    consent = require_bool(body, 'allow_trial')
    policy = body.get('shared_base_policy', 'pause')
    if not isinstance(policy, str) or policy not in ('pause', 'continue'):
        raise BusinessError(
            "shared_base_policy expects 'pause' or 'continue'",
            400, code="invalid_field",
        )
    try:
        day = date.fromisoformat(window).isoformat()
    except ValueError:
        return {'status': 'baseline', 'reason': 'invalid_production_day'}
    campaign = campaigns.read_live(conn, campaign_key)
    if campaign is None or not consent:
        return {'status': 'baseline',
                'reason': 'inactive_campaign' if campaign is None else 'no_consent'}

    quality = variant_quality(conn, campaign_key)
    pauses = shared_plate_pauses(conn, campaign_key, quality, policy)

    identity = sha256(reader.encode()).hexdigest()
    prior = conn.execute(
        'SELECT campaign, variant FROM proof_assignments WHERE day=? AND lane=? AND reader=?',
        (day, lane, identity),
    ).fetchone()
    if prior and prior['campaign'] != campaign_key:
        return {'status': 'baseline', 'reason': 'mutual_exclusion'}
    if (conn.execute(
            'SELECT count(*) FROM proof_assignments WHERE campaign=? AND day=?',
            (campaign_key, day)).fetchone()[0] >= campaign['quota'] and not prior):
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
            variant_ref = variant['ref']
            verdict = quality.get(variant_ref)
            if verdict is not None and verdict['open']:
                return {
                    'status': 'baseline',
                    'reason': 'quality_fuse',
                    'campaign': campaign_key,
                    'target_variant': variant_ref,
                    'failures': verdict['failures'],
                    'threshold': verdict['threshold'],
                    'fuse_ref': verdict['fuse_ref'],
                    'fuse_revision': verdict['revision'],
                    'recall_ref': active_recall_ref(conn, campaign_key, variant_ref),
                    'bucket': bucket,
                }
            if variant_ref in pauses:
                pause = pauses[variant_ref]
                peer_verdict = quality.get(pause['shared_with'], {})
                return {
                    'status': 'baseline',
                    'reason': 'shared_base_plate',
                    'campaign': campaign_key,
                    'target_variant': variant_ref,
                    'base_plate': pause['base_plate'],
                    'shared_with': pause['shared_with'],
                    'fuse_revision': peer_verdict.get('revision'),
                    'recall_ref': active_recall_ref(conn, campaign_key, variant_ref),
                    'bucket': bucket,
                }
            if prior and prior['variant'] != variant_ref:
                return {'status': 'baseline', 'reason': 'previous_assignment_disabled'}
            conn.execute(
                """INSERT OR IGNORE INTO proof_assignments
                   (day, lane, reader, campaign, variant, reader_key)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (day, lane, identity, campaign_key, variant_ref, reader),
            )
            return {
                'status': 'assigned',
                'variant': variant_ref,
                'label': variant['label'],
                'allocation_revision': allocation['revision'],
                'campaign_revision': campaign['revision'],
                'bucket': bucket,
                'quality': (
                    {'failures': verdict['failures'],
                     'threshold': verdict['threshold'],
                     'open': False,
                     'reports': verdict['reports']}
                    if verdict is not None else {'inspected': False}
                ),
            }
    return {'status': 'baseline', 'reason': 'holdout', 'bucket': bucket}
