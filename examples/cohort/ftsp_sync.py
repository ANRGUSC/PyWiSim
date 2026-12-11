"""Fixed-root FTSP-style synchronization, Maróti et al. §§3–4.

https://doi.org/10.1145/1031495.1031501
Keep up to four first-accepted, increasing-sequence timestamp samples and
fit an affine conversion by integer least squares. The simulator injects
the local oscillator (nominal 1 kHz, offset and signed ppm) and propagation
correction in ticks. Receive timestamps may be supplied by the adapter.
Ticks are restricted to 0–100000 and sequences to 1–65535 in one fresh
session. A wrap or reboot requires a fresh session. Reports floor the fit;
reject nonmonotone, unspaced and implausible fits. Relays with a fresh fit
may broadcast once per accepted sequence. No root election or claim about
hardware precision without measured timestamp and drift bounds.
"""

from dataclasses import dataclass, field


MAX_TICK = 100_000
MAX_SEQUENCE = 65535
SAMPLE_COUNT = 4
MIN_SPACING = 10
MAX_DELAY = 100


def bounded(value, low, high):
    return type(value) is int and low <= value <= high


@dataclass
class Clock:
    node: str
    root: str
    peers: frozenset[str]
    offset: int
    ppm: int
    holdover: int
    sequence: int = 0
    relayed: int = 0
    samples: list[tuple[int, int]] = field(default_factory=list)


def new(config):
    offset, ppm, holdover = config.get('offset', 0), config.get('ppm', 0), config.get('holdover', 2000)
    peers = frozenset(config.get('peers', []))
    if (config['id'] in peers or len(peers) > 8 or not bounded(offset, 0, MAX_TICK)
            or not bounded(ppm, -100_000, 100_000) or not bounded(holdover, 0, MAX_TICK)):
        raise ValueError('invalid clock configuration')
    return Clock(config['id'], config['root'], peers, offset, ppm, holdover)


def local_at(state, at):
    return state.offset + at * (1_000_000 + state.ppm) // 1_000_000


def fit(samples):
    count = len(samples)
    origin_x, origin_y = samples[0]
    positions = [(x - origin_x, y - origin_y) for x, y in samples]
    sum_x = sum(x for x, _ in positions)
    sum_y = sum(y for _, y in positions)
    denominator = count * sum(x * x for x, _ in positions) - sum_x * sum_x
    slope = count * sum(x * y for x, y in positions) - sum_x * sum_y
    if denominator <= 0 or not 9 * denominator <= 10 * slope <= 11 * denominator:
        return None
    return origin_x, origin_y, slope, denominator, sum_x, sum_y, count


def estimate(state, local):
    if not bounded(local, 0, MAX_TICK):
        return None
    if state.node == state.root:
        return local
    if len(state.samples) < 2 or not 0 <= local - state.samples[-1][0] <= state.holdover:
        return None
    model = fit(state.samples)
    if model is None:
        return None
    origin_x, origin_y, slope, denominator, sum_x, sum_y, count = model
    numerator = sum_y * denominator + slope * (count * (local - origin_x) - sum_x)
    return origin_y + numerator // (count * denominator)


def receive(state, event, local):
    frame = event.get('frame', {})
    seq, stamp, delay = frame.get('sequence'), frame.get('root_tick'), event.get('delay', 0)
    if (event.get('from') not in state.peers or frame.get('type') != 'sync' or frame.get('root') != state.root
            or not bounded(seq, state.sequence + 1, MAX_SEQUENCE) or not bounded(delay, 0, MAX_DELAY)
            or not bounded(stamp, 0, MAX_TICK - delay) or not bounded(local, 0, MAX_TICK)):
        return []
    reference = stamp + delay
    if state.samples and (local - state.samples[-1][0] < MIN_SPACING or reference <= state.samples[-1][1]):
        return []
    samples = (state.samples + [(local, reference)])[-SAMPLE_COUNT:]
    if len(samples) > 1 and fit(samples) is None:
        return []
    state.sequence, state.samples = seq, samples
    return [{'kind': 'sample', 'sequence': seq, 'local_tick': local, 'root_tick': reference}]


def step(state, event):
    kind = event['kind']
    local = event.get('local_tick', local_at(state, event['at']))
    if kind == 'receive' and state.node != state.root:
        return receive(state, event, local)
    reference = estimate(state, local)
    if kind == 'query':
        return [{'kind': 'clock', 'local_tick': local, 'root_tick': reference}]
    if kind != 'beacon' or not bounded(reference, 0, MAX_TICK):
        return []
    if state.node == state.root:
        if state.sequence == MAX_SEQUENCE:
            return []
        state.sequence += 1
    elif state.sequence == state.relayed:
        return []
    state.relayed = state.sequence
    return [{'kind': 'broadcast', 'frame': {'type': 'sync', 'root': state.root,
              'sequence': state.sequence, 'root_tick': reference}}]


def observe(state):
    return {'sequence': state.sequence, 'relayed': state.relayed,
            'samples': [list(sample) for sample in state.samples]}


if __name__ == '__main__':
    from .replay import main_for
    main_for('ftsp-sync')
