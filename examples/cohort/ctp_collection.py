"""CTP-style bounded, additive collection gradient with data-path repair."""

from dataclasses import dataclass, field

from . import beacon_etx as etx
from . import collection as common


ADVERTISEMENT = 0xE2
DATA = 0xE3
UNREACHABLE = 65_535
MAX_RANK = 60_000


@dataclass
class Collection:
    estimator: etx.Estimator
    sink: str
    adv_ttl: int
    hysteresis: int
    parent: str | None = None
    cost: int | None = None
    ads: dict = field(default_factory=dict)
    invalid: dict = field(default_factory=dict)
    ledger: common.Ledger = field(default_factory=common.Ledger)
    tx: int = -1
    origin: int = -1
    advertised: int = -1


def new(config):
    state = Collection(etx.new(config), config.get('sink', 'D'), config.get('adv_ttl_ms', 25_000), config.get('hysteresis', 150))
    if not etx.valid_id(state.sink) or not 1 <= state.adv_ttl < 2**31 or not 0 <= state.hysteresis <= MAX_RANK:
        raise ValueError('invalid collection configuration')
    if state.estimator.id == state.sink:
        state.cost = 0
    return state


def select(state):
    previous = state.parent, state.cost
    if state.estimator.id == state.sink:
        return []
    eligible = {}
    for node, advertised, cost in common.fresh_costs(state.estimator, state.ads, state.adv_ttl):
        if state.ads[node][:2] <= state.invalid.get(node, (0, 0)):
            continue
        if (advertised == 0) != (node == state.sink) or advertised + cost > MAX_RANK:
            continue
        eligible[node] = advertised + cost
    best = min(eligible, key=lambda node: (eligible[node], node), default=None)
    if state.parent in eligible:
        incumbent = eligible[state.parent]
        if best == state.parent or incumbent < eligible[best] + state.hysteresis:
            best = state.parent
    state.parent = best
    state.cost = eligible.get(best)
    if previous == (state.parent, state.cost):
        return []
    return [{'kind': 'route', 'parent': state.parent, 'cost': state.cost}]


def announcement(state):
    if state.advertised == common.MAX_U16:
        return []
    state.advertised += 1
    value = UNREACHABLE if state.cost is None else state.cost
    return [{'kind': 'broadcast', 'frame': common.advertise(ADVERTISEMENT, state.estimator, state.advertised, value)}]


def forward(state, item):
    if state.estimator.id == state.sink:
        return common.deliver(state, item)
    if state.parent is None:
        return common.drop(state, item, 'no-route')
    return common.request(state, DATA, state.parent, item, state.cost)


def receive_data(state, envelope):
    if envelope is None or not state.ledger.record(envelope):
        return []
    if state.cost is not None and state.cost < envelope.sender_cost <= MAX_RANK:
        return [forward(state, envelope.item)]
    sender = envelope.sender
    if sender in state.ads:
        state.invalid[sender] = state.ads[sender][:2]
    actions = [common.drop(state, envelope.item, 'inconsistent-gradient')]
    actions.extend(select(state))
    actions.extend(announcement(state))
    return actions


def step(state, event):
    kind = event['kind']
    output = etx.step(state.estimator, event)
    envelope = None
    if kind == 'receive':
        sender, raw = event['from'], event['frame']
        ad = common.parse_advertisement(ADVERTISEMENT, raw, sender, state.estimator.id)
        if ad is not None and (ad[2] <= MAX_RANK or ad[2] == UNREACHABLE):
            common.update_advertisement(state.ads, sender, ad, state.estimator.now)
        envelope = common.parse_data(DATA, raw, sender, state.estimator.id, has_cost=True)
    output.extend(select(state))
    if envelope is not None:
        output.extend(receive_data(state, envelope))
    elif kind == 'advertise':
        output.extend(announcement(state))
    elif kind == 'inject':
        item = common.new_item(state, event)
        if item is not None:
            output.append(forward(state, item))
    return output


def observe(state):
    return {'parent': state.parent, 'cost': state.cost, **state.ledger.observe()}


if __name__ == '__main__':
    from .replay import main_for

    main_for('ctp-collection')
