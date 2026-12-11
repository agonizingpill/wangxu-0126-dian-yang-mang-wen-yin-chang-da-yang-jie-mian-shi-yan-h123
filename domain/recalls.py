"""撤样单 · 质量熔断登记确认某款有错后，按实际领样工位逐张派单。

派单依据是领样台账 ``proof_assignments``（工位当场领到哪款），不是曝光回执
的抄录份数：同一张回执照抄五次、领样请求重试、撤样命令重复执行，都只会
命中 ``(campaign, variant, workstation)`` 的唯一约束与确定性单号，不重复派单。
"""
from hashlib import sha256
import re

from domain import campaigns as campaigns_module
from domain import fuses as fuses_module
from domain import proof_traffic
from domain import variants as variants_module
from domain.contract import require_int, require_text
from runtime.errors import BusinessError

_SLUG = re.compile(r"[^A-Za-z0-9]+")


def current(conn, reference):
    return conn.execute(
        "SELECT * FROM recalls_current WHERE ref=?",
        (reference,),
    ).fetchone()


def read_live(conn, reference):
    row = current(conn, reference)
    if row is None or row["withdrawn"]:
        return None
    campaign = campaigns_module.read_live(conn, row["campaign"])
    variant = variants_module.read_live(conn, row["variant"])
    if campaign is None or variant is None or variant["campaigns_ref"] != row["campaign"]:
        return None
    return dict(row)


def order_ref_for(campaign_key, variant_ref, workstation):
    """Deterministic order number so retries resolve to the same 撤样单."""
    raw = f"{campaign_key}:{variant_ref}:{workstation}"
    slug = _SLUG.sub("-", raw).strip("-").lower()
    if len(slug) <= 72:
        return f"ORD-{slug}"
    digest = sha256(raw.encode("utf-8")).hexdigest()[:16].upper()
    return f"ORD-{digest}"


def get_order(conn, reference):
    row = conn.execute("SELECT * FROM recall_orders WHERE ref=?", (reference,)).fetchone()
    return dict(row) if row else None


def _recipient_rows(conn, campaign_key, variant_ref, day=None, lane=None):
    """Distinct workstations whose persisted claim actually landed on the variant."""
    sql = """
        SELECT day, lane, reader, reader_key
        FROM proof_assignments
        WHERE campaign=? AND variant=?
    """
    args = [campaign_key, variant_ref]
    if day:
        sql += " AND day=?"
        args.append(day)
    if lane:
        sql += " AND lane=?"
        args.append(lane)
    sql += " ORDER BY day, lane, reader"
    return conn.execute(sql, args).fetchall()


def materialize_orders(conn, batch, day=None, lane=None):
    """Insert one order per qualifying workstation; existing orders are reused."""
    orders = []
    created = 0
    existing = 0
    rows = _recipient_rows(
        conn, batch["campaign"], batch["variant"], day=day, lane=lane,
    )
    for row in rows:
        workstation = row["reader_key"] or row["reader"]
        reference = order_ref_for(batch["campaign"], batch["variant"], workstation)
        if get_order(conn, reference) is not None:
            existing += 1
        else:
            conn.execute(
                """INSERT INTO recall_orders
                   (ref, recall_ref, recall_revision, campaign, variant,
                    workstation, reader_hash, day, lane, confirmed_by, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dispatched')""",
                (
                    reference,
                    batch["ref"],
                    batch["revision"],
                    batch["campaign"],
                    batch["variant"],
                    workstation,
                    row["reader"],
                    row["day"],
                    row["lane"],
                    batch["trigger_ref"],
                ),
            )
            created += 1
        orders.append(get_order(conn, reference))
    return {
        "orders": orders,
        "created": created,
        "existing": existing,
        "total": len(orders),
    }


def _confirm_fuse(conn, campaign_key, variant_ref, trigger):
    """Ground the withdrawal in the live quality-fuse registry."""
    quality = proof_traffic.variant_quality(conn, campaign_key)
    verdict = quality.get(variant_ref)
    confirmed_by = trigger
    if trigger:
        fuse = fuses_module.read_live(conn, trigger)
        if fuse is None:
            raise BusinessError("Trigger fuse record is unavailable", code="stale_reference")
        owner = conn.execute(
            """SELECT v.ref AS variant
               FROM fuses_current AS f
               JOIN exposures_current AS e
                 ON e.ref=f.exposures_ref AND e.revision=f.exposures_revision AND e.withdrawn=0
               JOIN allocations_current AS a
                 ON a.ref=e.allocations_ref AND a.revision=e.allocations_revision AND a.withdrawn=0
               JOIN variants_current AS v
                 ON v.ref=a.variants_ref AND v.revision=a.variants_revision AND v.withdrawn=0
               WHERE f.ref=?""",
            (trigger,),
        ).fetchone()
        if owner is None or owner["variant"] != variant_ref:
            raise BusinessError(
                "The late re-inspection record does not confirm this variant",
                code="recall_not_confirmed",
            )
        verdict = quality.get(variant_ref)
    if verdict is None or not verdict["open"]:
        raise BusinessError(
            "Quality fuse registry has not reached the stop line for this variant",
            code="recall_not_confirmed",
        )
    if confirmed_by is None:
        confirmed_by = verdict["fuse_ref"]
    return verdict, confirmed_by


def run(conn, body, role):
    """Register (or idempotently replay) a recall batch and dispatch its orders."""
    reference = require_text(body, "ref", limit=80)
    campaign_key = require_text(body, "campaign", limit=80)
    variant_ref = require_text(body, "variant", limit=80)
    reason = require_text(
        body, "reason", limit=400,
        default="质量熔断登记达到停发线，对当场领取该款界面的工位办理撤样",
    )
    source = require_text(body, "source", limit=80, default=role)
    trigger = require_text(body, "trigger", limit=80, default="", allow_empty=True) or None
    day = require_text(body, "day", limit=10, default="", allow_empty=True) or None
    lane = require_text(body, "lane", limit=80, default="", allow_empty=True) or None
    expect = body.get("expected_revision", 0)
    if type(expect) is not int or not 0 <= expect <= 1_000_000_000:
        raise BusinessError("expected_revision expects an integer", 400, code="invalid_field")

    campaign = campaigns_module.read_live(conn, campaign_key)
    if campaign is None:
        raise BusinessError("Campaign does not exist or is withdrawn", 404, code="not_found")
    variant = variants_module.read_live(conn, variant_ref)
    if variant is None or variant["campaigns_ref"] != campaign_key:
        raise BusinessError("Variant does not belong to the campaign", 404, code="not_found")

    verdict, confirmed_by = _confirm_fuse(conn, campaign_key, variant_ref, trigger)

    old = current(conn, reference)
    if old is None:
        if "expected_revision" in body and expect != 0:
            raise BusinessError("Revision changed since last inspection", code="stale_revision")
        score = max(0, min(100, 100 - verdict["failures"] * 10))
        conn.execute(
            """INSERT INTO recalls_revisions
               (ref, revision, withdrawn, source, prior, campaign, variant,
                trigger_ref, reason, policy, rank, score)
               VALUES (?, 1, 0, ?, NULL, ?, ?, ?, ?, 'recall', 1, ?)""",
            (reference, source, campaign_key, variant_ref, confirmed_by, reason, score),
        )
        batch = dict(current(conn, reference))
        dispatch = materialize_orders(conn, batch, day=day, lane=lane)
        return {
            **batch,
            "status": "current",
            "idempotent": False,
            **dispatch,
        }

    if old["withdrawn"]:
        raise BusinessError("Withdrawn recall references are closed", code="withdrawn")
    if "expected_revision" in body and expect != old["revision"]:
        raise BusinessError("Revision changed since last inspection", code="stale_revision")
    if old["campaign"] != campaign_key or old["variant"] != variant_ref:
        raise BusinessError(
            "Recall reference is already registered for another campaign/variant",
            code="recall_ref_mismatch",
        )
    # 重复办理同一撤样：补齐可能缺失的派单，但绝不新增重复单。
    batch = dict(old)
    dispatch = materialize_orders(conn, batch, day=day, lane=lane)
    return {
        **batch,
        "status": "current",
        "idempotent": True,
        **dispatch,
    }


def inspect(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    row = current(conn, reference)
    if row is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    live = read_live(conn, reference)
    if live is None and role == "viewer":
        return {"ref": reference, "revision": row["revision"], "status": "unavailable"}
    orders = [dict(r) for r in conn.execute(
        "SELECT * FROM recall_orders WHERE recall_ref=? ORDER BY ref", (reference,),
    ).fetchall()]
    return {
        **dict(row),
        "status": "current" if live is not None else "unavailable",
        "order_count": len(orders),
        "orders": orders,
    }


def history(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    prior_to = require_int(body, "before_revision", 1, 1_000_000_001, default=1_000_000_001)
    maximum = require_int(body, "limit", 1, 100, default=25)
    rows = conn.execute(
        "SELECT * FROM recalls_revisions WHERE ref=? AND revision<? ORDER BY revision DESC LIMIT ?",
        (reference, prior_to, maximum),
    ).fetchall()
    if not rows and current(conn, reference) is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    return {"ref": reference, "revisions": [dict(row) for row in rows]}


def withdraw(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    expect = require_int(body, "expected_revision", 1, 1_000_000_000)
    reason = require_text(body, "reason", limit=400)
    old = current(conn, reference)
    if old is None:
        raise BusinessError("Reference does not exist", 404, code="not_found")
    if old["revision"] != expect:
        raise BusinessError("Revision changed since last inspection", code="stale_revision")
    if old["withdrawn"]:
        return {"ref": reference, "revision": expect, "status": "withdrawn"}
    conn.execute(
        """INSERT INTO recalls_revisions
           (ref, revision, withdrawn, source, prior, campaign, variant,
            trigger_ref, reason, policy, rank, score)
           SELECT ref, revision+1, 1, ?, revision, campaign, variant,
                  trigger_ref, reason, policy, rank, score
           FROM recalls_revisions WHERE ref=? AND revision=?""",
        (reason, reference, expect),
    )
    return {"ref": reference, "revision": expect + 1, "status": "withdrawn"}


def available(conn, body, role):
    cursor = require_text(body, "after", limit=80, default="", allow_empty=True)
    maximum = require_int(body, "limit", 1, 100, default=25)
    campaign_key = require_text(body, "campaign", limit=80, default="", allow_empty=True)
    sql = "SELECT ref FROM recalls_current WHERE ref>? AND withdrawn=0"
    args = [cursor]
    if campaign_key:
        sql += " AND campaign=?"
        args.append(campaign_key)
    sql += " ORDER BY ref"
    candidates = conn.execute(sql, args).fetchall()
    entries = []
    for candidate in candidates:
        row = read_live(conn, candidate["ref"])
        if row is None:
            continue
        row["order_count"] = conn.execute(
            "SELECT count(*) FROM recall_orders WHERE recall_ref=?",
            (candidate["ref"],),
        ).fetchone()[0]
        entries.append(row)
        if len(entries) >= maximum:
            break
    return {"entries": entries,
            "after": entries[-1]["ref"] if len(entries) == maximum else None}


def list_orders(conn, body, role):
    """按活动查询撤样单：单号、发给哪个工位、要撤哪款。"""
    campaign_key = require_text(body, "campaign", limit=80, default="", allow_empty=True)
    variant_ref = require_text(body, "variant", limit=80, default="", allow_empty=True)
    recall_ref = require_text(body, "recall_ref", limit=80, default="", allow_empty=True)
    workstation = require_text(body, "workstation", limit=400, default="", allow_empty=True)
    cursor = require_text(body, "after", limit=80, default="", allow_empty=True)
    maximum = require_int(body, "limit", 1, 500, default=200)

    filters = []
    args = []
    if campaign_key:
        filters.append("campaign=?")
        args.append(campaign_key)
    if variant_ref:
        filters.append("variant=?")
        args.append(variant_ref)
    if recall_ref:
        filters.append("recall_ref=?")
        args.append(recall_ref)
    if workstation:
        filters.append("workstation=?")
        args.append(workstation)
    where = (" WHERE " + " AND ".join(filters)) if filters else ""
    total = conn.execute(
        f"SELECT count(*) FROM recall_orders{where}", args,
    ).fetchone()[0]

    page_args = [*args]
    page_sql = f"SELECT * FROM recall_orders{where}"
    if cursor:
        page_sql += (" WHERE " if not filters else " AND ") + "ref>?"
        page_args.append(cursor)
    page_sql += " ORDER BY ref LIMIT ?"
    page_args.append(maximum + 1)
    rows = conn.execute(page_sql, page_args).fetchall()
    entries = [dict(row) for row in rows[:maximum]]
    return {
        "entries": entries,
        "total": total,
        "returned": len(entries),
        "after": entries[-1]["ref"] if len(rows) > maximum else None,
        "campaign": campaign_key or None,
    }


def inspect_order(conn, body, role):
    reference = require_text(body, "ref", limit=80)
    order = get_order(conn, reference)
    if order is None:
        raise BusinessError("Recall order does not exist", 404, code="not_found")
    return order
