"""CoAP-style confirmable datagrams. RFC 7252 sections 4.2, 4.4-4.5, 4.8.2.
https://www.rfc-editor.org/rfc/rfc7252.html#section-4.2

CON carries a u16 message ID and a u16 application value. ACK echoes only
the ID; sender metadata is the endpoint identity. This profile does not
implement CoAP encoding, reset, congestion control, or request tokens.
An initial timeout is supplied explicitly; timers double after each retry.
A sender keeps one exchange and protects each destination/ID until its
initial send time plus lifetime. A receiver retains the first admitted
source/ID until its first receive time plus lifetime, exclusive. During
reuse, applications must also allow all old datagrams to expire and the
receiver entry to expire. Sender and receiver tables reject admission
when full; live entries are never evicted. State must persist for the
exchange lifetime and identities must be authentic. ACK means receipt,
while effect is the separately visible first application execution.
"""

MAX_WIRE = (1 << 16) - 1
MAX_ENTRIES = 32
MAX_TOKEN = (1 << 32) - 1


def new(config):
    lifetime = config.get("lifetime_ms", 247_000)
    base = config.get("initial_timeout_ms", 2_000)
    retries = config.get("max_retries", 4)
    capacity = config.get("capacity", 8)
    if not (0 < base <= 60_000 and 0 <= retries <= 4
            and ((1 << (retries + 1)) - 1) * base < lifetime <= MAX_TOKEN
            and 0 < capacity <= MAX_ENTRIES):
        raise ValueError("invalid exchange limits")
    return {
        "id": config["id"], "lifetime": lifetime, "base": base, "retries": retries,
        "capacity": capacity, "token": 0, "out": None, "recent": {}, "received": {},
        "effects": 0, "completed": 0, "failed": 0,
    }


def _u16(value):
    return type(value) is int and 0 <= value <= MAX_WIRE


def _peer(value, own):
    return isinstance(value, str) and len(value) == 1 and "A" <= value <= "Z" and value != own


def _send_con(state, now):
    exchange = state["out"]
    if state["token"] == MAX_TOKEN:
        state["out"] = None
        state["failed"] += 1
        return [{"kind": "failed", "mid": exchange["mid"]}]
    state["token"] += 1
    exchange["attempts"] += 1
    delay = state["base"] << (exchange["attempts"] - 1)
    exchange["deadline"] = min(now + delay, exchange["expires"])
    packet = {"type": "con", "mid": exchange["mid"], "value": exchange["value"]}
    return [
        {"kind": "send", "to": exchange["peer"], "frame": packet},
        {"kind": "timer", "at": exchange["deadline"], "event": {"kind": "timer", "token": state["token"]}},
    ]


def _begin(state, event):
    now, peer, mid, value = (event[key] for key in ("at", "peer", "mid", "value"))
    if not _peer(peer, state["id"]) or not _u16(mid) or not _u16(value):
        return []
    key = (peer, mid)
    if state["out"] is not None or key in state["recent"] or len(state["recent"]) == state["capacity"]:
        return [{"kind": "busy", "mid": mid}]
    expires = now + state["lifetime"]
    state["recent"][key] = expires
    state["out"] = {"peer": peer, "mid": mid, "value": value, "attempts": 0, "expires": expires}
    return _send_con(state, now)


def _receive(state, event):
    peer, frame = event["from"], event["frame"]
    if not _peer(peer, state["id"]) or not isinstance(frame, dict) or not _u16(frame.get("mid")):
        return []
    mid = frame["mid"]
    if frame.get("type") == "ack" and set(frame) == {"type", "mid"}:
        exchange = state["out"]
        if exchange and (exchange["peer"], exchange["mid"]) == (peer, mid):
            state["out"] = None
            state["completed"] += 1
            return [{"kind": "completed", "mid": mid, "attempts": exchange["attempts"]}]
    if frame.get("type") != "con" or set(frame) != {"type", "mid", "value"} or not _u16(frame["value"]):
        return []
    key = (peer, mid)
    ack = {"kind": "send", "to": peer, "frame": {"type": "ack", "mid": mid}}
    if key in state["received"]:
        return [ack]
    if len(state["received"]) == state["capacity"]:
        return []
    state["received"][key] = event["at"] + state["lifetime"]
    state["effects"] += 1
    return [{"kind": "effect", "from": peer, "mid": mid, "value": frame["value"]}, ack]


def step(state, event):
    now = event["at"]
    for name in ("recent", "received"):
        table = state[name]
        state[name] = {key: expiry for key, expiry in table.items() if expiry > now}
    exchange = state["out"]
    actions = []
    if exchange and now >= exchange["expires"]:
        state["out"] = None
        state["failed"] += 1
        actions.append({"kind": "failed", "mid": exchange["mid"]})
        exchange = None
    if event["kind"] == "request":
        return actions + _begin(state, event)
    if event["kind"] == "receive":
        return actions + _receive(state, event)
    if event["kind"] == "timer" and exchange and event["token"] == state["token"]:
        if now < exchange["deadline"]:
            return actions
        if exchange["attempts"] <= state["retries"]:
            return actions + _send_con(state, now)
        state["out"] = None
        state["failed"] += 1
        return actions + [{"kind": "failed", "mid": exchange["mid"]}]
    return actions


def observe(state):
    return {
        "pending": state["out"]["mid"] if state["out"] else None,
        "effects": state["effects"], "completed": state["completed"], "failed": state["failed"],
        "cached": len(state["received"]),
    }


if __name__ == "__main__":
    from .replay import main_for

    main_for("coap-confirmable")
