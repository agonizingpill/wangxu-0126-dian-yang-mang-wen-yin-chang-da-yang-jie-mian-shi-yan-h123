"""Install stable fixtures and replay the actual command handlers."""
import json
from pathlib import Path

from domain import campaigns, variants, allocations, exposures, fuses
from runtime.errors import BusinessError

DATA = Path(__file__).resolve().parents[1] / "fixtures" / "desk.json"
MODULES = {
    'campaigns': campaigns,
    'variants': variants,
    'allocations': allocations,
    'exposures': exposures,
    'fuses': fuses,
}


def samples():
    return json.loads(DATA.read_text(encoding="utf-8"))


def seed(conn):
    source = samples()
    for key, module in MODULES.items():
        record = source[key]
        if module.current(conn, record["ref"]) is None:
            module.apply(conn, record, "operator")
    return {"examples": len(source), "desk": 'fuse-1'}


def demo(conn):
    source = samples()
    target = source['fuses']["ref"]
    clean = fuses.inspect(conn, {"ref": target}, "viewer")
    changed = {**source['fuses'], **{'failures': 8}, "ref": "correction-example"}
    try:
        fuses.apply(conn, changed, "operator")
    except BusinessError as error:
        dirty = error.payload()
    else:
        raise RuntimeError("Dirty example unexpectedly accepted")
    reference = source['campaigns']["ref"]
    stop = campaigns.withdraw(conn, {"ref": reference, "expected_revision": 1, "reason": "source change"}, "admin")
    now = fuses.inspect(conn, {"ref": target}, "viewer")
    return {"result": clean, "dirty": dirty, "source_revision": stop, "current_view": now}
