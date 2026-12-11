"""Discrete Trickle timer from RFC 6206 sections 4.2 and 6.5.
https://www.rfc-editor.org/rfc/rfc6206.html#section-4.2

An advertisement is a u16 version. Equal is consistent. Any other version
is inconsistent and a newer version is adopted. Start chooses an injected
length in [Imin, Imax]; each interval takes an injected uniform integer
offset draw in [0, floor(I/2)) in addition to the listen-only half. Time is
integer milliseconds, so the decision time is ceil(I/2) + draw. k=0
represents infinity (suppression is disabled). The consistency counter
saturates at 65535. Both timer requests carry a nonwrapping generation;
an elapsed or already decided transmission timer is silent. Interval
service may be late and starts the next interval at the actual service
time. Reset at Imin leaves the timer and counter alone. Version and
timer generation lifetimes require a fresh run before wrap.
"""

MAX_VERSION = (1 << 16) - 1
MAX_GENERATION = (1 << 32) - 1


def new(config):
    minimum, maximum, redundancy = (config[key] for key in ("imin", "imax", "k"))
    if not 2 <= minimum <= maximum <= MAX_GENERATION or not 0 <= redundancy <= MAX_VERSION:
        raise ValueError("invalid Trickle configuration")
    return {
        "imin": minimum, "imax": maximum, "k": redundancy, "version": 0,
        "generation": 0, "interval": 0, "c": 0, "decided": False,
        "tx": 0, "end": 0, "announcements": 0,
    }


def _begin(state, now, interval, draw):
    half = (interval + 1) // 2
    if type(draw) is not int or not 0 <= draw < interval - half:
        raise ValueError("draw outside second-half range")
    if state["generation"] == MAX_GENERATION:
        state["interval"] = 0
        return [{"kind": "generation_exhausted"}]
    state["generation"] += 1
    state.update(interval=interval, c=0, decided=False, tx=now + half + draw, end=now + interval)
    return [
        {"kind": "timer", "at": state["tx"],
         "event": {"kind": "timer", "timer": "tx", "generation": state["generation"]}},
        {"kind": "timer", "at": state["end"],
         "event": {"kind": "timer", "timer": "interval", "generation": state["generation"]}},
    ]


def step(state, event):
    kind, now = event["kind"], event["at"]
    if kind == "start" and state["generation"] == 0:
        interval = event.get("interval", state["imin"])
        if not state["imin"] <= interval <= state["imax"]:
            raise ValueError("initial interval outside configured range")
        return _begin(state, now, interval, event["draw"])
    interval = state["interval"]
    if not interval:
        return []
    if kind == "receive":
        frame = event["frame"]
        if not isinstance(frame, dict) or set(frame) != {"type", "version"} or frame["type"] != "advertisement":
            return []
        version = frame["version"]
        if type(version) is not int or not 0 <= version <= MAX_VERSION:
            return []
        if version == state["version"]:
            state["c"] = min(MAX_VERSION, state["c"] + 1)
            return []
        state["version"] = max(state["version"], version)
    if kind in ("receive", "reset") and interval > state["imin"]:
        return _begin(state, now, state["imin"], event["draw"])
    if kind == "update":
        version = event["version"]
        if type(version) is not int or not state["version"] < version <= MAX_VERSION:
            return []
        state["version"] = version
        return _begin(state, now, state["imin"], event["draw"])
    if kind != "timer" or event["generation"] != state["generation"]:
        return []
    if event["timer"] == "interval" and now >= state["end"]:
        return _begin(state, now, min(2 * interval, state["imax"]), event["draw"])
    if event["timer"] != "tx" or state["decided"] or not state["tx"] <= now < state["end"]:
        return []
    state["decided"] = True
    if state["k"] and state["c"] >= state["k"]:
        return []
    state["announcements"] += 1
    return [{"kind": "broadcast", "frame": {"type": "advertisement", "version": state["version"]}}]


def prepare_event(state, event, rng):
    """Add the adapter's RNG draw to a live, otherwise unannotated event."""
    if "draw" in event:
        return event
    kind = event["kind"]
    next_interval = None
    current = state["interval"]
    if kind == "start" and state["generation"] == 0:
        initial = event.get("interval")
        if initial is None:
            initial = rng.randint(state["imin"], state["imax"])
        event = {**event, "interval": initial}
        next_interval = initial
    elif current:
        if (kind == "timer" and event.get("timer") == "interval"
                and event.get("generation") == state["generation"] and event["at"] >= state["end"]):
            next_interval = min(2 * current, state["imax"])
        elif kind == "update" and type(event.get("version")) is int and event["version"] > state["version"]:
            next_interval = state["imin"]
        elif current > state["imin"]:
            frame = event.get("frame")
            if kind == "reset" or (kind == "receive" and isinstance(frame, dict)
                    and frame.get("type") == "advertisement" and "version" in frame
                    and frame["version"] != state["version"]):
                next_interval = state["imin"]
    if next_interval is not None and next_interval >= 2:
        return {**event, "draw": rng.randrange(next_interval // 2)}
    return event


def observe(state):
    return {
        "version": state["version"], "generation": state["generation"], "interval": state["interval"],
        "consistency": state["c"], "decided": state["decided"], "announcements": state["announcements"],
    }


if __name__ == "__main__":
    from .replay import main_for

    main_for("trickle")
