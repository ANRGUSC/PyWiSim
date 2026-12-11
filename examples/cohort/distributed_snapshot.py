"""Chandy–Lamport snapshot, §§3.1–3.3.

https://lamport.azurewebsites.net/pubs/chandy.pdf
Each node captures local app send/receive counts and records the ordered
application IDs on still-open incoming channels. Frames use one nonwrapping
sequence per outgoing channel for both DATA and MARKER. One snapshot ID is
admitted in a fresh run. FIFO mode buffers at most eight future frames per
incoming channel and suppresses duplicates. Gaps require retransmission or
reliable service outside this example. Termination requires an initiator that
can reach every node, eventual marker delivery despite gaps, and enough space
to record at most eight crossing messages per channel. A dedicated unordered
mode bypasses FIFO to illustrate the invalid-cut boundary.
"""

from dataclasses import dataclass, field


WINDOW = 8
MAX_SEQUENCE = 65535


@dataclass
class Snapshot:
    incoming: tuple[str, ...]
    outgoing: tuple[str, ...]
    snapshot: int
    fifo: bool
    sent: int = 0
    received: int = 0
    tx: dict[str, int] = field(default_factory=dict)
    rx: dict[str, int] = field(default_factory=dict)
    pending: dict[str, dict] = field(default_factory=dict)
    captures: dict[str, list] = field(default_factory=dict)
    closed: set[str] = field(default_factory=set)
    recorded: dict | None = None
    status: str = 'idle'


def new(config):
    incoming, outgoing = tuple(config['incoming']), tuple(config['outgoing'])
    if (any(len(peers) > 8 or len(set(peers)) != len(peers) or config['id'] in peers
            for peers in (incoming, outgoing)) or not 1 <= config['snapshot'] <= MAX_SEQUENCE):
        raise ValueError('invalid snapshot configuration')
    state = Snapshot(incoming, outgoing, config['snapshot'], config.get('fifo', True))
    state.tx = dict.fromkeys(outgoing, 1)
    state.rx = dict.fromkeys(incoming, 1)
    state.pending = {peer: {} for peer in incoming}
    return state


def send(state, peer, frame_type, field, value):
    sequence = state.tx[peer]
    state.tx[peer] += 1
    return {'kind': 'send', 'to': peer, 'frame': {'type': frame_type, 'sequence': sequence, field: value}}


def fail(state, reason):
    state.status = 'failed'
    return [{'kind': 'snapshot-error', 'snapshot': state.snapshot, 'reason': reason}]


def capture(state):
    state.recorded = {'sent': state.sent, 'received': state.received}
    state.captures = {peer: [] for peer in state.incoming}
    if any(sequence > MAX_SEQUENCE for sequence in state.tx.values()):
        return fail(state, 'sequence-exhausted')
    state.status = 'recording'
    return [send(state, peer, 'marker', 'snapshot', state.snapshot) for peer in state.outgoing]


def complete(state):
    if state.status == 'recording' and len(state.closed) == len(state.incoming):
        state.status = 'complete'
        return [{'kind': 'snapshot', 'snapshot': state.snapshot, 'local': state.recorded.copy(),
                 'channels': {peer: data.copy() for peer, data in state.captures.items()}}]
    return []


def deliver(state, peer, frame):
    if frame['type'] == 'data':
        state.received += 1
        if state.status == 'recording' and peer not in state.closed:
            if len(state.captures[peer]) == WINDOW:
                return fail(state, 'capture-full')
            state.captures[peer].append(frame['value'])
        return []
    if frame['snapshot'] != state.snapshot or state.status in ('complete', 'failed'):
        return []
    actions = capture(state) if state.status == 'idle' else []
    if state.status == 'recording':
        state.closed.add(peer)
        actions.extend(complete(state))
    return actions


def receive(state, peer, frame):
    if peer not in state.rx:
        return []
    frame_type, sequence = frame.get('type'), frame.get('sequence')
    field = {'data': 'value', 'marker': 'snapshot'}.get(frame_type)
    if (field is None or type(sequence) is not int or not 1 <= sequence <= MAX_SEQUENCE
            or type(frame.get(field)) is not int or not 0 <= frame[field] <= MAX_SEQUENCE):
        return []
    if not state.fifo:
        return deliver(state, peer, frame)
    expected = state.rx[peer]
    if not expected <= sequence <= expected + WINDOW:
        return []
    pending = state.pending[peer]
    pending.setdefault(sequence, frame.copy())
    actions = []
    while state.rx[peer] in pending:
        actions.extend(deliver(state, peer, pending.pop(state.rx[peer])))
        state.rx[peer] += 1
    return actions


def step(state, event):
    kind = event['kind']
    if kind == 'send-data':
        peer, value = event.get('to'), event.get('value')
        if (peer in state.tx and state.tx[peer] <= MAX_SEQUENCE
                and type(value) is int and 0 <= value <= MAX_SEQUENCE):
            state.sent += 1
            return [send(state, peer, 'data', 'value', value)]
    if kind == 'start' and state.status == 'idle':
        return capture(state) + complete(state)
    if kind == 'receive':
        return receive(state, event.get('from'), event.get('frame', {}))
    return []


def observe(state):
    return {'status': state.status, 'local': state.recorded,
            'channels': state.captures, 'closed': sorted(state.closed),
            'sent': state.sent, 'received': state.received}


if __name__ == '__main__':
    from .replay import main_for
    main_for('distributed-snapshot')
