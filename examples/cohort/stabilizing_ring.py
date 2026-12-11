"""Dijkstra's K-state ring, EWD 426, first solution.

https://www.cs.utexas.edu/~EWD/transcriptions/EWD04xx/EWD426.html
Choose K >= number of nodes. A central daemon schedules one enabled node
at a time, with an atomic predecessor read. Cached mode is a separate
wireless experiment: the predecessor emits (sequence, value) advertisements
and an activation uses the last received value. Increasing sequence numbers
exclude reordered repeats, but cannot make a delayed read current. No reboot
or sequence reuse within one run. A node never acts using an unknown cache.
"""

from dataclasses import dataclass


MAX_SEQUENCE = 65535


@dataclass
class RingNode:
    node: str
    predecessor: str
    bottom: bool
    modulus: int
    mode: str
    value: int
    sequence: int = 0
    cached_sequence: int = 0
    cached_value: int | None = None
    moves: int = 0


def enabled(bottom, value, predecessor_value):
    return (value == predecessor_value) if bottom else (value != predecessor_value)


def new(config):
    n, modulus = config['size'], config['modulus']
    mode = config.get('mode', 'atomic')
    if not (2 <= n <= modulus <= 256 and 0 <= config['value'] < modulus and mode in ('atomic', 'cached')):
        raise ValueError('invalid ring configuration')
    return RingNode(config['id'], config['predecessor'], config['bottom'], modulus, mode, config['value'])


def step(state, event):
    kind = event['kind']
    if kind == 'advertise' and state.mode == 'cached' and state.sequence < MAX_SEQUENCE:
        state.sequence += 1
        return [{'kind': 'broadcast', 'frame': {'type': 'register', 'sequence': state.sequence, 'value': state.value}}]
    if kind == 'receive' and state.mode == 'cached' and event.get('from') == state.predecessor:
        frame = event.get('frame', {})
        seq, value = frame.get('sequence'), frame.get('value')
        if (frame.get('type') == 'register' and type(seq) is int and type(value) is int
                and state.cached_sequence < seq <= MAX_SEQUENCE and 0 <= value < state.modulus):
            state.cached_sequence, state.cached_value = seq, value
    if kind != 'activate':
        return []
    read = event.get('read') if state.mode == 'atomic' else state.cached_value
    if type(read) is not int or not 0 <= read < state.modulus or not enabled(state.bottom, state.value, read):
        return []
    before = state.value
    state.value = (before + 1) % state.modulus if state.bottom else read
    state.moves += 1
    return [{'kind': 'move', 'before': before, 'read': read, 'after': state.value}]


def observe(state):
    return {'value': state.value, 'moves': state.moves, 'cached_value': state.cached_value}


if __name__ == '__main__':
    from .replay import main_for
    main_for('stabilizing-ring')
