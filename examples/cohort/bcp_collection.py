"""Common-rate Backpressure Collection with an explicit send ownership boundary."""

from dataclasses import dataclass, field

from . import beacon_etx as etx
from . import collection as common


ADVERTISEMENT = 0xE4
DATA = 0xE5
MAX_QUEUE = 16
MAX_PARAMETER = 255


@dataclass
class Backpressure:
    estimator: etx.Estimator
    sink: str
    adv_ttl: int
    capacity: int
    penalty: int
    rate: int
    queue: list = field(default_factory=list)
    ads: dict = field(default_factory=dict)
    ledger: common.Ledger = field(default_factory=common.Ledger)
    tx: int = -1
    origin: int = -1
    advertised: int = -1


def new(config):
    state = Backpressure(etx.new(config), config.get('sink', 'D'), config.get('adv_ttl_ms', 25_000), config.get('queue_capacity', MAX_QUEUE), config.get('penalty', 1), config.get('rate', 1))
    if not etx.valid_id(state.sink) or not 1 <= state.adv_ttl < 2**31 or not 1 <= state.capacity <= MAX_QUEUE:
        raise ValueError('invalid queue configuration')
    if not 0 <= state.penalty <= MAX_PARAMETER or not 1 <= state.rate <= MAX_PARAMETER:
        raise ValueError('invalid score configuration')
    return state


def select(state):
    """Choose the first maximum positive score in ascending node order."""
    scores = []
    best, highest = None, 0
    for node, backlog, cost in common.fresh_costs(state.estimator, state.ads, state.adv_ttl):
        score = (etx.SCALE * (len(state.queue) - backlog) - state.penalty * cost) * state.rate
        scores.append({'peer': node, 'backlog': backlog, 'etx': cost, 'score': score})
        if score > highest:
            best, highest = node, score
    return best, scores


def accept(state, item):
    if state.estimator.id == state.sink:
        return [common.deliver(state, item)]
    if len(state.queue) == state.capacity:
        return [common.drop(state, item, 'queue-full')]
    state.queue.append(item)
    return []


def step(state, event):
    kind = event['kind']
    output = etx.step(state.estimator, event)
    if kind == 'receive':
        sender, raw = event['from'], event['frame']
        ad = common.parse_advertisement(ADVERTISEMENT, raw, sender, state.estimator.id)
        if ad is not None and ad[2] <= MAX_QUEUE and (sender != state.sink or ad[2] == 0):
            common.update_advertisement(state.ads, sender, ad, state.estimator.now)
        envelope = common.parse_data(DATA, raw, sender, state.estimator.id, has_cost=False)
        if envelope is not None and state.ledger.record(envelope):
            output.extend(accept(state, envelope.item))
    elif kind == 'inject':
        item = common.new_item(state, event)
        if item is not None:
            output.extend(accept(state, item))
    elif kind == 'advertise' and state.advertised < common.MAX_U16:
        state.advertised += 1
        output.append({'kind': 'broadcast', 'frame': common.advertise(ADVERTISEMENT, state.estimator, state.advertised, len(state.queue))})
    elif kind == 'service' and state.queue:
        best, scores = select(state)
        output.append({'kind': 'choice', 'peer': best, 'backlog': len(state.queue), 'scores': scores})
        if best is not None:
            output.append(common.request(state, DATA, best, state.queue.pop(0)))
    return output


def observe(state):
    return {'queued': [item.identity() for item in state.queue], **state.ledger.observe()}


if __name__ == '__main__':
    from .replay import main_for

    main_for('bcp-collection')
