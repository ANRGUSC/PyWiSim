"""Shared wire fields and bounded receive accounting for collection variants."""

from dataclasses import dataclass, field

from . import beacon_etx as etx


MAX_U16 = 65_535
MAX_HOPS = 15


@dataclass(frozen=True)
class Item:
    origin: str
    epoch: int
    sequence: int
    value: int
    hops: int = 0

    def identity(self):
        return [self.origin, self.epoch, self.sequence]


@dataclass
class Envelope:
    sender: str
    epoch: int
    sequence: int
    target: str
    item: Item
    sender_cost: int | None


@dataclass
class Ledger:
    injected: int = 0
    sent: int = 0
    delivered: int = 0
    dropped: int = 0
    duplicates: int = 0
    incoming: dict[str, tuple[int, int]] = field(default_factory=dict)

    def record(self, envelope):
        watermark = (envelope.epoch, envelope.sequence)
        known = self.incoming.get(envelope.sender)
        if known is not None and watermark <= known:
            self.duplicates += 1
            return False
        self.incoming[envelope.sender] = watermark
        return True

    def observe(self):
        return {name: getattr(self, name) for name in ('injected', 'sent', 'delivered', 'dropped', 'duplicates')}


def data_frame(tag, state, target, item, sender_cost=None):
    link = state.estimator
    raw = [tag, ord(link.id), *etx.u16(link.epoch), *etx.u16(state.tx), ord(target),
           ord(item.origin), *etx.u16(item.epoch), *etx.u16(item.sequence), *etx.u16(item.value), item.hops + 1]
    if sender_cost is not None:
        raw.extend(etx.u16(sender_cost))
    return raw


def parse_data(tag, raw, sender, target, has_cost):
    if not etx.valid_bytes(raw) or len(raw) != (17 if has_cost else 15) or raw[0] != tag:
        return None
    if chr(raw[1]) != sender or not etx.valid_id(sender) or chr(raw[6]) != target or sender == target:
        return None
    epoch, origin_epoch = etx.read_u16(raw, 2), etx.read_u16(raw, 8)
    if not epoch or not origin_epoch or not 65 <= raw[7] <= 90 or not 1 <= raw[14] <= MAX_HOPS:
        return None
    item = Item(chr(raw[7]), origin_epoch, etx.read_u16(raw, 10), etx.read_u16(raw, 12), raw[14])
    return Envelope(sender, epoch, etx.read_u16(raw, 4), target, item, etx.read_u16(raw, 15) if has_cost else None)


def advertise(tag, estimator, sequence, value):
    return [tag, ord(estimator.id), *etx.u16(estimator.epoch), *etx.u16(sequence), *etx.u16(value)]


def parse_advertisement(tag, raw, sender, own):
    if not etx.valid_bytes(raw) or len(raw) != 8 or raw[0] != tag or not etx.valid_id(sender):
        return None
    if raw[1] != ord(sender) or sender == own or etx.read_u16(raw, 2) == 0:
        return None
    return etx.read_u16(raw, 2), etx.read_u16(raw, 4), etx.read_u16(raw, 6)


def fresh_costs(estimator, advertisements, ttl):
    for node, peer in sorted(estimator.peers.items()):
        row = advertisements.get(node)
        if row is None or row[0] != peer.epoch or estimator.now - row[3] >= ttl:
            continue
        cost = etx.acknowledged_cost(*estimator.sample(node))
        if cost is not None:
            yield node, row[2], cost


def update_advertisement(table, sender, advertised, now):
    previous = table.get(sender)
    if previous is None or advertised[:2] > previous[:2]:
        table[sender] = (*advertised, now)


def new_item(state, event):
    value = event['value']
    if type(value) is not int or not 0 <= value <= MAX_U16 or state.origin == MAX_U16:
        return None
    state.origin += 1
    state.ledger.injected += 1
    return Item(state.estimator.id, state.estimator.epoch, state.origin, value)


def drop(state, item, reason):
    state.ledger.dropped += 1
    return {'kind': 'drop', 'item': item.identity(), 'reason': reason}


def deliver(state, item):
    state.ledger.delivered += 1
    return {'kind': 'deliver', 'item': item.identity(), 'value': item.value}


def request(state, tag, target, item, sender_cost=None):
    if item.hops == MAX_HOPS:
        return drop(state, item, 'hop-limit')
    if state.tx == MAX_U16:
        return drop(state, item, 'sequence-exhausted')
    state.tx += 1
    state.ledger.sent += 1
    return {'kind': 'send', 'to': target, 'frame': data_frame(tag, state, target, item, sender_cost)}
