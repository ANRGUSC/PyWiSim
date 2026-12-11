"""Binary Spray and Wait with an irreversible permission reservation.
Spyropoulos, Psounis and Raghavendra (2005), Definition 3.2.
https://courses.cs.duke.edu/fall05/cps296.1/papers/paper-SpyPso.pdf#page=1

A single fresh run has one source, destination, u16 message ID and u16
payload. Only the source starts with a live budget of 1-255 permissions.
On contact with a relay known to lack a copy, a holder of n>1 reserves
floor(n/2) for that peer and retains ceil(n/2). Contact with the
destination can reserve one permission for direct delivery, even when
the holder has only one. An event declares a contact and the peer's
observed presence. Sender and recipient metadata plus message ID form
the unique transfer identity. A sender keeps a spent marker per peer.

The sender deducts the permissions before requesting the original send.
Later contact retransmits the exact pending grant, without reserving
extra permissions. A first recipient admission moves its permissions from
transfer to relay-held (or consumes one at the destination). Matching
duplicates are ACKed again and cannot re-admit. The pending ACK record
is send metadata, not a second set of permissions. A lost grant can
strand its permissions indefinitely: senders never reclaim on timeout
or missing ACK. The destination publishes at most one application
delivery and may ACK other direct sends carrying the same payload.
Bounded state assumes at most 26 letter IDs, authentic sends and stable
identities, no reboot and no message ID reuse during the fresh run.
"""

U16_MAX = (1 << 16) - 1
MAX_BUDGET = 255
TRANSFER_TYPES = ("grant", "deliver")


def _u16(value):
    return type(value) is int and 0 <= value <= U16_MAX


def _letter(value):
    return isinstance(value, str) and len(value) == 1 and "A" <= value <= "Z"


def new(config):
    own, source, dest = (config[key] for key in ("id", "source", "destination"))
    budget, message_id = (config[key] for key in ("budget", "message"))
    if (not all(_letter(node) for node in (own, source, dest)) or source == dest
            or type(budget) is not int or not 1 <= budget <= MAX_BUDGET or not _u16(message_id)):
        raise ValueError("invalid contact session configuration")
    payload = config.get("value") if own == source else None
    if own == source and not _u16(payload):
        raise ValueError("invalid source payload")
    return {
        "id": own, "source": source, "dest": dest, "budget": budget, "message": message_id,
        "payload": payload, "held": budget if own == source else 0,
        "pending": {}, "spent": set(), "accepted": {}, "delivered": False,
    }


def _send(to, frame):
    return {"kind": "send", "to": to, "frame": frame.copy()}


def _contact(state, event):
    peer = event["peer"]
    if not _letter(peer) or peer == state["id"]:
        return []
    pending = state["pending"].get(peer)
    if pending is not None:
        return [_send(peer, pending)]
    if peer in state["spent"] or not state["held"]:
        return []
    if peer == state["dest"]:
        kind, count = "deliver", 1
    elif (peer != state["source"] and not event.get("peer_has_copy", False) and state["held"] > 1):
        kind, count = "grant", state["held"] // 2
    else:
        return []
    frame = {"type": kind, "message": state["message"], "count": count, "value": state["payload"]}
    state["held"] -= count
    state["pending"][peer] = frame
    state["spent"].add(peer)
    return [_send(peer, frame)]


def _receive(state, event):
    peer, frame = event["from"], event["frame"]
    if (not _letter(peer) or peer == state["id"]
            or not isinstance(frame, dict) or not _u16(frame.get("message")) or frame["message"] != state["message"]):
        return []
    kind = frame.get("type")
    if kind == "ack":
        pending = state["pending"].get(peer)
        if pending and set(frame) == {"type", "message", "transfer"} and frame["transfer"] == pending["type"]:
            del state["pending"][peer]
        return []
    if (kind not in TRANSFER_TYPES or set(frame) != {"type", "message", "count", "value"}
            or not _u16(frame["value"]) or type(frame["count"]) is not int or peer == state["dest"]
            or (kind == "deliver") != (state["id"] == state["dest"])
            or (kind == "deliver" and frame["count"] != 1)
            or (kind == "grant" and not 1 <= frame["count"] <= state["budget"] // 2)):
        return []
    reply = _send(peer, {"type": "ack", "message": state["message"], "transfer": kind})
    if peer in state["accepted"]:
        return [reply] if state["accepted"][peer] == frame else []
    if kind == "grant" and (state["id"] == state["source"] or state["accepted"]):
        return []
    if state["payload"] is not None and frame["value"] != state["payload"]:
        return []
    state["accepted"][peer] = frame.copy()
    state["payload"] = frame["value"]
    if kind == "grant":
        state["held"] += frame["count"]
        return [reply]
    if state["delivered"]:
        return [reply]
    state["delivered"] = True
    return [{"kind": "delivered", "value": state["payload"]}, reply]


def step(state, event):
    if event["kind"] == "contact":
        return _contact(state, event)
    if event["kind"] == "receive":
        return _receive(state, event)
    return []


def observe(state):
    return {
        "held": state["held"], "delivered": state["delivered"],
        "pending": {peer: frame["count"] for peer, frame in sorted(state["pending"].items())},
        "accepted": {peer: frame["count"] for peer, frame in sorted(state["accepted"].items())},
    }


if __name__ == "__main__":
    from .replay import main_for

    main_for("spray-and-wait")
