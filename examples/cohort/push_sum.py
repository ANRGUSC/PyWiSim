"""Integer Push-Sum after Kempe, Dobra and Gehrke, §3 Algorithm 1.

https://david-kempe.com/publications/aggregation.pdf
One fixed fresh run uses stable admitted peers and transfers numbered 1–32
per origin (never reused). An injected destination replaces an RNG draw.
Send the floor of half of each nonnegative component, keep the remainder,
and skip splitting if the outgoing weight would be zero. Positive initial
weight is in common fixed-point units. The supplied send/accept sequence
identifies in-flight or lost mass. There is no loss recovery or guaranteed
average convergence under these rounding and scheduling rules.
"""

from dataclasses import dataclass, field


MAX_TRANSFERS = 32
MAX_MASS = (1 << 31) - 1


@dataclass
class PushSum:
    peers: frozenset[str]
    mass: int
    weight: int
    sent: int = 0
    receipts: dict[str, int] = field(default_factory=dict)


def new(config):
    peers = frozenset(config['peers'])
    mass, weight = config['sum'], config['weight']
    if config['id'] in peers or len(peers) > 8 or not (0 <= mass <= MAX_MASS and 1 <= weight <= MAX_MASS):
        raise ValueError('invalid Push-Sum configuration')
    return PushSum(peers, mass, weight)


def step(state, event):
    if event['kind'] == 'push':
        peer = event.get('to')
        if peer not in state.peers or state.sent == MAX_TRANSFERS or state.weight < 2:
            return []
        mass, weight = state.mass // 2, state.weight // 2
        state.mass -= mass
        state.weight -= weight
        state.sent += 1
        frame = {'type': 'share', 'transfer': state.sent, 'sum': mass, 'weight': weight}
        return [{'kind': 'send', 'to': peer, 'frame': frame}]
    if event['kind'] != 'receive' or event.get('from') not in state.peers:
        return []
    sender, frame = event['from'], event.get('frame', {})
    transfer, mass, weight = (frame.get(field) for field in ('transfer', 'sum', 'weight'))
    if (frame.get('type') != 'share' or any(type(value) is not int for value in (transfer, mass, weight))
            or not 1 <= transfer <= MAX_TRANSFERS or not 0 <= mass <= MAX_MASS - state.mass
            or not 1 <= weight <= MAX_MASS - state.weight):
        return []
    bit = 1 << (transfer - 1)
    seen = state.receipts.get(sender, 0)
    if seen & bit:
        return []
    state.receipts[sender] = seen | bit
    state.mass += mass
    state.weight += weight
    return [{'kind': 'accepted', 'from': sender, 'transfer': transfer, 'sum': mass, 'weight': weight}]


def observe(state):
    return {'sum': state.mass, 'weight': state.weight, 'sent': state.sent}


def in_flight(trace):
    """Return unresolved shares keyed by (sender, transfer) in an authentic trace."""
    pending = {}
    for node, action in trace:
        if action['kind'] == 'send':
            frame = action['frame']
            pending[node, frame['transfer']] = (action['to'], frame['sum'], frame['weight'])
        elif action['kind'] == 'accepted':
            identity = (action['from'], action['transfer'])
            if pending.get(identity) != (node, action['sum'], action['weight']):
                raise ValueError('receipt lacks matching pending emission')
            del pending[identity]
    return pending


if __name__ == '__main__':
    from .replay import main_for
    main_for('push-sum')
