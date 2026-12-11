"""Replay prescribed radio and timer events against independent protocol nodes."""

import argparse
import hashlib
import importlib
import json
import re
from pathlib import Path

from pywisim import EventLoop, Node


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "cohort"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
COHORT = {
    "coap-confirmable", "trickle", "tag-aggregation", "g-counter", "spray-and-wait",
    "paged-dissemination", "ctp-collection", "distributed-snapshot", "stabilizing-ring",
    "push-sum", "ftsp-sync", "sixp-schedule", "orw-forwarding", "beacon-etx", "bcp-collection",
}


class ProtocolNode(Node):
    """Connect an event/action core to PyWiSim's node interface."""

    def __init__(self, protocol, node, config):
        super().__init__(node)
        self.protocol = protocol
        self.state = protocol.new({**config, "id": node})

    def transition(self, event):
        return self.protocol.step(self.state, event)

    def dispatch(self, event):
        at = round(self.net.loop.time * 1000)
        event = {**event, "at": at, "node": self.nid}
        prepare = getattr(self.protocol, "prepare_event", None)
        if prepare is not None:
            event = prepare(self.state, event, self.net.rng)
        actions = self.transition(event)
        for action in actions:
            match action.get("kind"):
                case "send":
                    self.unicast(action["to"], action["frame"])
                case "broadcast":
                    self.broadcast(action["frame"])
                case "timer":
                    delay = action["at"] - at
                    if delay < 0:
                        raise ValueError("timer requested in the past")
                    self.schedule(delay / 1000, self.dispatch, action.get("event", {"kind": "timer"}))
                case _:
                    self.net.log(f"{self.nid}: {action}")
        return actions

    def on_receive(self, msg, sender):
        self.dispatch({"kind": "receive", "from": sender, "frame": msg})

    def observe(self):
        return self.protocol.observe(self.state)


def check_step(node, event, expected, position):
    observed = node.transition(event)
    if observed != expected:
        raise AssertionError(f"event {position} {event!r}: expected {expected!r}, got {observed!r}")


def replay_case(protocol, case):
    loop = EventLoop()
    nodes = {name: ProtocolNode(protocol, name, config) for name, config in case["nodes"].items()}
    previous = -1
    for position, row in enumerate(case["events"], 1):
        event = {key: value for key, value in row.items() if key != "expect"}
        at = event["at"]
        if type(at) is not int or at < max(0, previous):
            raise ValueError(f"event {position}: invalid monotone timestamp {at!r}")
        previous = at
        node = nodes[event["node"]]
        loop.schedule(at, check_step, node, event, row["expect"], position)
    loop.run(until=max(previous, 0))
    for key, expected in case["final"].items():
        observed = nodes[key].observe()
        if observed != expected:
            raise AssertionError(f"node {key}: expected final {expected!r}, got {observed!r}")


def replay(path):
    raw = path.read_bytes()
    fixture = json.loads(raw)
    slug = fixture["protocol"]
    if fixture["version"] != 1 or not SLUG.fullmatch(slug) or slug != path.stem:
        raise ValueError(f"{path}: incompatible fixture identity")
    protocol = importlib.import_module(f"examples.cohort.{slug.replace('-', '_')}")
    cases = fixture["cases"]
    names = {case["name"] for case in cases}
    if not cases or len(cases) != len(names):
        raise ValueError(f"{path}: expected distinct case names")
    for case in cases:
        try:
            replay_case(protocol, case)
        except (AssertionError, KeyError, ValueError) as error:
            raise AssertionError(f"{slug} / {case['name']}: {error}") from error
    print(f"{slug}: {len(cases)} cases passed, sha256={hashlib.sha256(raw).hexdigest()}")
    return len(cases)


def main_for(slug=None):
    parser = argparse.ArgumentParser(description=__doc__)
    if slug is None:
        parser.add_argument("protocol", nargs="*", help="protocol slugs (default: all fixtures)")
    args = parser.parse_args()
    slugs = [slug] if slug else args.protocol
    if any(not SLUG.fullmatch(value) for value in slugs):
        parser.error("expected protocol slugs")
    files = [FIXTURES / f"{value}.json" for value in slugs] if slugs else sorted(FIXTURES.glob("*.json"))
    if not slugs and {path.stem for path in files} != COHORT:
        actual = {path.stem for path in files}
        parser.error(f"fixture inventory mismatch: missing {sorted(COHORT - actual)}, extra {sorted(actual - COHORT)}")
    case_count = sum(replay(path) for path in files)
    print(f"{len(files)} protocols, {case_count} cases")


if __name__ == "__main__":
    main_for()
