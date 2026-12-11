"""State-based G-counter and periodic anti-entropy.
Shapiro et al., INRIA RR-7506, section 3.1.2 and Specification 6.
https://www.lip6.fr/Marc.Shapiro/papers/2011/Comprehensive-CRDTs-RR7506-2011-01.pdf#page=16

All nodes use the same fixed, sorted A-Z replica list and u16 group ID.
Each replica increments its own u32 component and refuses overflow.
A summary carries the u16 group and one u32 component per replica,
in the configured order. Merge is componentwise max and value is a
u64-sized sum (at most 26 * (2**32 - 1)). Authenticated collaborators
are assumed to relay truthful prior states. A summary claiming a greater
self-owned component is rejected. Duplicate and stale summaries cannot
increase a component already greater or equal. Stable identity requires
retaining the local component across reboot, or excluding that identity
until a new group is configured. Timer generations do not wrap.
"""

U16_MAX = (1 << 16) - 1
U32_MAX = (1 << 32) - 1


def _valid_word(value):
    return type(value) is int and 0 <= value <= U32_MAX


def new(config):
    peers = tuple(config["replicas"])
    group = config.get("group", 0)
    period = config.get("period_ms", 1000)
    if (not peers or any(not isinstance(peer, str) or len(peer) != 1 or not "A" <= peer <= "Z" for peer in peers)
            or peers != tuple(sorted(set(peers))) or config["id"] not in peers
            or type(group) is not int or not 0 <= group <= U16_MAX
            or type(period) is not int or not 1 <= period <= U32_MAX):
        raise ValueError("invalid counter configuration")
    components = list(config.get("initial", [0] * len(peers)))
    if len(components) != len(peers) or not all(_valid_word(word) for word in components):
        raise ValueError("invalid restored counter state")
    return {
        "replicas": peers, "index": peers.index(config["id"]), "components": components,
        "group": group, "period": period, "token": 0, "due": None,
    }


def _timer(state, now):
    if state["token"] == U32_MAX:
        state["due"] = None
        return {"kind": "generation_exhausted"}
    state["token"] += 1
    state["due"] = now + state["period"]
    return {"kind": "timer", "at": state["due"], "event": {"kind": "timer", "token": state["token"]}}


def _merge(state, event):
    frame, sender = event["frame"], event["from"]
    if (sender not in state["replicas"] or sender == state["replicas"][state["index"]]
            or not isinstance(frame, dict) or set(frame) != {"type", "group", "components"}
            or frame["type"] != "summary" or type(frame["group"]) is not int or frame["group"] != state["group"]):
        return
    vector = frame["components"]
    current = state["components"]
    index = state["index"]
    if (not isinstance(vector, list) or len(vector) != len(current)
            or not all(_valid_word(word) for word in vector) or vector[index] > current[index]):
        return
    state["components"] = [max(left, right) for left, right in zip(current, vector)]


def step(state, event):
    kind, now = event["kind"], event["at"]
    if kind == "start" and state["token"] == 0:
        return [_timer(state, now)]
    if kind == "increment":
        amount = event.get("amount", 1)
        components, index = state["components"], state["index"]
        if type(amount) is not int or not 1 <= amount <= U32_MAX:
            return []
        if amount > U32_MAX - components[index]:
            return [{"kind": "overflow"}]
        components[index] += amount
    elif kind == "receive":
        _merge(state, event)
    elif (kind == "timer" and state["due"] is not None
          and event["token"] == state["token"] and now >= state["due"]):
        return [
            {"kind": "broadcast", "frame": {
                "type": "summary", "group": state["group"], "components": state["components"].copy(),
            }},
            _timer(state, now),
        ]
    return []


def observe(state):
    vector = state["components"].copy()
    return {"components": vector, "value": sum(vector)}


if __name__ == "__main__":
    from .replay import main_for

    main_for("g-counter")
