"""Bounded directional beacon-window estimator shared by collection examples."""

from dataclasses import dataclass, field


TAG = 0xE1
WINDOW = 20
MASK = (1 << WINDOW) - 1
MAX_PEERS = 8
MAX_REPORTS = 2
MAX_SEQUENCE = 65_535
SCALE = 100
DEFAULT_TTL_MS = 25_000


def valid_id(node):
    return isinstance(node, str) and len(node) == 1 and 'A' <= node <= 'Z'


def u16(value):
    return [value & 255, value >> 8]


def read_u16(raw, index):
    return raw[index] | (raw[index + 1] << 8)


def valid_bytes(raw):
    return isinstance(raw, (bytes, list)) and all(type(x) is int and 0 <= x <= 255 for x in raw)


def frame(sender, epoch, sequence, reports):
    raw = [TAG, ord(sender), *u16(epoch), *u16(sequence), len(reports)]
    for subject, boot, end, received in reports:
        raw.extend([ord(subject), *u16(boot), *u16(end), received])
    return raw


def parse(raw):
    if not valid_bytes(raw) or len(raw) < 7 or raw[0] != TAG or not 65 <= raw[1] <= 90:
        return None
    epoch = read_u16(raw, 2)
    count = raw[6]
    if epoch == 0 or count > MAX_REPORTS or len(raw) != 7 + 6 * count:
        return None
    reports = []
    for index in range(7, len(raw), 6):
        subject, boot, end, received = raw[index], read_u16(raw, index + 1), read_u16(raw, index + 3), raw[index + 5]
        if not 65 <= subject <= 90 or subject == raw[1] or boot == 0 or received > expected(end):
            return None
        if any(previous[0] == chr(subject) for previous in reports):
            return None
        reports.append((chr(subject), boot, end, received))
    return chr(raw[1]), epoch, read_u16(raw, 4), reports


def expected(end):
    return min(WINDOW, end + 1)


def ceiling_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def directional_cost(ratio):
    return ceiling_div(SCALE * ratio[1], ratio[0]) if ratio and ratio[0] else None


def acknowledged_cost(incoming, outgoing):
    if not incoming or not outgoing or incoming[0] == 0 or outgoing[0] == 0:
        return None
    return ceiling_div(SCALE * incoming[1] * outgoing[1], incoming[0] * outgoing[0])


@dataclass
class Peer:
    epoch: int
    high: int
    bits: int
    updated: int
    feedback: tuple[int, int, int] | None = None  # end, received, update ms


@dataclass
class Estimator:
    id: str
    epoch: int
    ttl: int
    capacity: int
    now: int = 0
    sequence: int = -1
    cursor: str = ''
    peers: dict[str, Peer] = field(default_factory=dict)
    watermark: dict[str, tuple[int, int]] = field(default_factory=dict)

    def expire(self, at):
        self.now = at
        expired = [node for node, peer in self.peers.items() if at - peer.updated >= self.ttl]
        for node in expired:
            self.peers.pop(node)

    def probe(self):
        if self.sequence == MAX_SEQUENCE:
            return None
        self.sequence += 1
        ordered = sorted(self.peers, key=lambda node: (node <= self.cursor, node))
        reports = []
        for node in ordered[:MAX_REPORTS]:
            peer = self.peers[node]
            reports.append((node, peer.epoch, peer.high, peer.bits.bit_count()))
            self.cursor = node
        return frame(self.id, self.epoch, self.sequence, reports)

    def receive(self, sender, raw):
        packet = parse(raw)
        if packet is None or packet[0] != sender or sender == self.id:
            return False
        _, epoch, sequence, reports = packet
        known = self.watermark.get(sender)
        peer = self.peers.get(sender)
        if known and (epoch < known[0] or (peer is None and (epoch, sequence) <= known)):
            return False
        if peer is None or epoch > peer.epoch:
            if peer is None and len(self.peers) == self.capacity:
                victim = min(self.peers, key=lambda node: (self.peers[node].updated, node))
                self.peers.pop(victim)
            peer = Peer(epoch, sequence, 1, self.now)
            self.peers[sender] = peer
        elif sequence <= peer.high:
            offset = peer.high - sequence
            if offset < WINDOW:
                peer.bits |= 1 << offset
            return False  # Reordered input never refreshes freshness or feedback.
        else:
            shift = sequence - peer.high
            peer.bits = 1 if shift >= WINDOW else ((peer.bits << shift) | 1) & MASK
            peer.high = sequence
            peer.updated = self.now
        self.watermark[sender] = (epoch, sequence)
        for subject, boot, end, count in reports:
            if subject != self.id or boot != self.epoch or not 0 <= self.sequence - end < WINDOW:
                continue
            if peer.feedback is None or (end, count) > peer.feedback[:2]:
                peer.feedback = (end, count, self.now)
        return True

    def sample(self, node):
        peer = self.peers.get(node)
        if peer is None:
            return None, None
        incoming = (peer.bits.bit_count(), expected(peer.high))
        outgoing = None
        if peer.feedback is not None:
            end, count, updated = peer.feedback
            if self.now - updated < self.ttl and self.sequence - end < WINDOW:
                outgoing = (count, expected(end))
        return incoming, outgoing


def new(config):
    node = config['id']
    epoch = config.get('epoch', 1)
    ttl = config.get('ttl_ms', DEFAULT_TTL_MS)
    capacity = config.get('capacity', MAX_PEERS)
    if not valid_id(node) or not 1 <= epoch <= MAX_SEQUENCE or not 1 <= ttl <= 2**31 - 1 or not 1 <= capacity <= MAX_PEERS:
        raise ValueError('invalid estimator configuration')
    return Estimator(node, epoch, ttl, capacity)


def step(state, event):
    state.expire(event['at'])
    if event['kind'] == 'probe':
        raw = state.probe()
        return [{'kind': 'broadcast', 'frame': raw}] if raw is not None else []
    if event['kind'] == 'receive':
        state.receive(event['from'], event['frame'])
    return []


def observe(state):
    peers = {}
    for node, peer in sorted(state.peers.items()):
        incoming, outgoing = state.sample(node)
        peers[node] = {
            'epoch': peer.epoch,
            'end': peer.high,
            'incoming': list(incoming),
            'outgoing': list(outgoing) if outgoing is not None else None,
            'incoming_cost': directional_cost(incoming),
            'outgoing_cost': directional_cost(outgoing),
            'ack_cost': acknowledged_cost(incoming, outgoing),
        }
    return {'sequence': state.sequence, 'peers': peers}


if __name__ == '__main__':
    from .replay import main_for

    main_for('beacon-etx')
