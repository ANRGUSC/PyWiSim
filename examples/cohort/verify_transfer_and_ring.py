"""Check bounded ring transitions and Push-Sum mass accounting on the host."""

from functools import cache
from itertools import product
import json

from . import push_sum, stabilizing_ring
from .replay import FIXTURES


def ring_exploration(size):
    modulus = size
    graph = {}
    legitimate = set()
    for values in product(range(modulus), repeat=size):
        successors = []
        for i, value in enumerate(values):
            read = values[i - 1]
            state = stabilizing_ring.new({
                'id': str(i), 'predecessor': str((i - 1) % size), 'mode': 'atomic',
                'bottom': i == 0, 'size': size, 'modulus': modulus, 'value': value,
            })
            actions = stabilizing_ring.step(state, {'kind': 'activate', 'read': read})
            can_move = (read == value) == (i == 0)
            assert bool(actions) == can_move
            if can_move:
                successors.append(values[:i] + (state.value,) + values[i + 1:])
        assert successors, values
        if len(successors) == 1:
            legitimate.add(values)
        graph[values] = successors

    assert all(graph[values][0] in legitimate for values in legitimate)
    visiting = set()

    @cache
    def longest(values):
        if values in legitimate:
            return 0
        assert values not in visiting, f'illegitimate cycle through {values}'
        visiting.add(values)
        result = 1 + max(longest(next_values) for next_values in graph[values])
        visiting.remove(values)
        return result

    return len(graph), len(legitimate), max(longest(values) for values in graph)


def push_sum_accounting():
    fixture = json.loads((FIXTURES / 'push-sum.json').read_text(encoding='utf-8'))
    loss = fixture['cases'][0]
    nodes = {node: push_sum.new({**config, 'id': node}) for node, config in loss['nodes'].items()}
    initial = (sum(node.mass for node in nodes.values()), sum(node.weight for node in nodes.values()))
    trace = []
    for row in loss['events']:
        node = row['node']
        actions = push_sum.step(nodes[node], row)
        trace.extend((node, action) for action in actions)
        pending = push_sum.in_flight(trace)
        mass = sum(node.mass for node in nodes.values()) + sum(share[1] for share in pending.values())
        weight = sum(node.weight for node in nodes.values()) + sum(share[2] for share in pending.values())
        assert (mass, weight) == initial
    assert pending == {('B', 1): ('A', 150, 192)}
    return initial, pending


if __name__ == '__main__':
    for size in (2, 3, 4):
        states, legitimate, max_moves = ring_exploration(size)
        print(f'ring N=K={size}: {states} states, {legitimate} legitimate, worst case {max_moves} moves')
    initial, outstanding = push_sum_accounting()
    print(f'Push-Sum total mass and weight {initial}; outstanding {outstanding}')
