"""ORW-style forwarding with fixed ranks and explicit duty-cycle events.

Ghadimi et al., Opportunistic Routing in Low Duty-Cycle Wireless Sensor
Networks, Sections 3.5 and 3.6 (https://doi.org/10.1145/2533686).
An awake receiver with a strictly smaller rank may reserve a queue slot;
it sends when that slot's contention timer is served. A received copy
from a better-ranked relay cancels the reservation. This demo injects
rank and wake state in place of ORW's EDC estimation and MAC probing.

Wire: tag 0xD2, ASCII origin, u16 little-endian packet sequence, u16
little-endian transmitter rank. Rank 0 denotes the sink. One pending
slot and at most 32 remembered (origin, sequence) identities per fresh
run. No eviction, sequence wrap, or restart within the identity lifetime.
On exhaustion, admission stops. Authenticated topology and frozen metric
are assumptions of the strict-rank claim. This protocol requests
broadcasts and reports deliveries, without retries or a delivery promise.
"""

from dataclasses import dataclass, field


TAG = 0xD2
MAX_IDENTITIES = 32
U16 = 65535


def wire(origin, seq, rank):
    return [TAG, ord(origin), seq & 255, seq >> 8, rank & 255, rank >> 8]


def decode(frame):
    if (
        not isinstance(frame, list) or len(frame) != 6
        or any(type(value) is not int or not 0 <= value <= 255 for value in frame)
        or frame[0] != TAG or not 65 <= frame[1] <= 90
    ):
        return None
    return chr(frame[1]), frame[2] + 256 * frame[3], frame[4] + 256 * frame[5]


@dataclass
class Relay:
    node: str
    rank: int
    delay: int
    awake: bool = False
    pending: tuple[str, int, int] | None = None
    seen: set[tuple[str, int]] = field(default_factory=set)
    sent: int = 0
    delivered: int = 0
    suppressed: int = 0


def new(config):
    rank, delay = config["rank"], config.get("delay", 1)
    if not 0 <= rank <= U16 or not 1 <= delay <= U16:
        raise ValueError("rank and contention delay outside bounds")
    return Relay(config["id"], rank, delay, config.get("awake", False))


def step(relay, event):
    kind = event["kind"]
    if kind == "wake":
        relay.awake = event["awake"]
    elif kind == "originate":
        seq = event["seq"]
        if relay.awake and relay.rank and type(seq) is int and 0 <= seq <= U16:
            identity = (relay.node, seq)
            if identity not in relay.seen and len(relay.seen) < MAX_IDENTITIES:
                relay.seen.add(identity)
                relay.sent += 1
                return [{"kind": "broadcast", "frame": wire(*identity, relay.rank)}]
    elif kind == "timer":
        if relay.pending is None:
            return []
        origin, seq, due = relay.pending
        if (event.get("origin"), event.get("seq"), event.get("due")) != (origin, seq, due) or event["at"] < due:
            return []
        relay.pending = None
        if relay.awake:
            relay.sent += 1
            return [{"kind": "broadcast", "frame": wire(origin, seq, relay.rank)}]
    elif kind == "receive" and relay.awake:
        packet = decode(event.get("frame"))
        if packet is None:
            return []
        origin, seq, previous_rank = packet
        identity = (origin, seq)
        if relay.pending and relay.pending[:2] == identity and 0 < previous_rank < relay.rank:
            relay.pending = None
            relay.suppressed += 1
            return [{"kind": "suppressed", "origin": origin, "seq": seq}]
        if previous_rank <= relay.rank or identity in relay.seen or len(relay.seen) >= MAX_IDENTITIES:
            return []
        if relay.rank == 0:
            relay.seen.add(identity)
            relay.delivered += 1
            return [{"kind": "delivered", "origin": origin, "seq": seq}]
        if relay.pending is None:
            due = event["at"] + relay.delay
            relay.seen.add(identity)
            relay.pending = (origin, seq, due)
            return [{"kind": "timer", "at": due, "event": {
                "kind": "timer", "origin": origin, "seq": seq, "due": due,
            }}]
    return []


def observe(relay):
    return {"sent": relay.sent, "delivered": relay.delivered, "suppressed": relay.suppressed,
            "pending": list(relay.pending) if relay.pending is not None else None}


if __name__ == "__main__":
    from .replay import main_for

    main_for("orw-forwarding")
