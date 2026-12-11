"""CLI and HTTP command table for 点样 · 盲文印厂打样界面实验."""
from domain import campaigns, variants, allocations, exposures, fuses, recalls

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'campaign': (campaigns.apply, TEAM),
    'inspect-campaign': (campaigns.inspect, ALL),
    'history-campaign': (campaigns.history, TEAM),
    'withdraw-campaign': (campaigns.withdraw, ADMIN),
    'list-campaign': (campaigns.available, ALL),
    'variant': (variants.apply, TEAM),
    'inspect-variant': (variants.inspect, ALL),
    'history-variant': (variants.history, TEAM),
    'withdraw-variant': (variants.withdraw, ADMIN),
    'list-variant': (variants.available, ALL),
    'allocation': (allocations.apply, TEAM),
    'inspect-allocation': (allocations.inspect, ALL),
    'history-allocation': (allocations.history, TEAM),
    'withdraw-allocation': (allocations.withdraw, ADMIN),
    'list-allocation': (allocations.available, ALL),
    'exposure': (exposures.apply, TEAM),
    'inspect-exposure': (exposures.inspect, ALL),
    'history-exposure': (exposures.history, TEAM),
    'withdraw-exposure': (exposures.withdraw, ADMIN),
    'list-exposure': (exposures.available, ALL),
    'fuse': (fuses.apply, TEAM),
    'inspect-fuse': (fuses.inspect, ALL),
    'history-fuse': (fuses.history, TEAM),
    'withdraw-fuse': (fuses.withdraw, ADMIN),
    'list-fuse': (fuses.available, ALL),
    'recall': (recalls.run, TEAM),
    'issue-recall-orders': (recalls.run, TEAM),
    'inspect-recall': (recalls.inspect, ALL),
    'history-recall': (recalls.history, TEAM),
    'withdraw-recall': (recalls.withdraw, ADMIN),
    'list-recall': (recalls.available, ALL),
    'list-recall-orders': (recalls.list_orders, ALL),
    'recall-orders': (recalls.list_orders, ALL),
    'inspect-recall-order': (recalls.inspect_order, ALL),
}

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-campaign',
    'history-campaign',
    'withdraw-campaign',
    'list-campaign',
    'variant',
    'inspect-variant',
    'history-variant',
    'withdraw-variant',
    'list-variant',
    'allocation',
    'inspect-allocation',
    'history-allocation',
    'withdraw-allocation',
    'list-allocation',
    'exposure',
    'inspect-exposure',
    'history-exposure',
    'withdraw-exposure',
    'list-exposure',
    'fuse',
    'inspect-fuse',
    'history-fuse',
    'withdraw-fuse',
    'list-fuse',
    'inspect-recall',
    'history-recall',
    'withdraw-recall',
    'list-recall',
    'list-recall-orders',
    'recall-orders',
    'inspect-recall-order',
})


from domain import proof_traffic
OPERATIONS['select-proof-interface'] = (proof_traffic.assign, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'select-proof-interface'}
