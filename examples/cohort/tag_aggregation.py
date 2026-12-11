"""Fixed-tree TAG-style SUM and COUNT, Madden et al. (OSDI 2002), section 4.1.
https://www.usenix.org/legacy/publications/library/proceedings/osdi02/tech/full_papers/madden/madden_html/paperhtml.html

An external controller opens each epoch with one i16 sample per node and
closes it at a deadline. Tree distribution, clock sync and partial recovery
are outside this profile. Parent and expected child subtree counts are
fixed in a tree of at most 26 nodes. Reports contain type, epoch (u32),
subtree sum (i32) and count (u8). Sender metadata identifies a direct
child, and authentic reports must reflect that child's complete subtree.
One report per expected child is admitted per epoch. The root publishes
only when complete. An incomplete close reports its missing children and
keeps the epoch closed. Larger epochs supersede the current epoch;
rollover requires a fresh run with stale messages excluded.
"""

MIN_SAMPLE = -(1 << 15)
MAX_SAMPLE = (1 << 15) - 1
MAX_EPOCH = (1 << 32) - 1
MAX_NODES = 26


def _valid_id(value):
    return isinstance(value, str) and len(value) == 1 and "A" <= value <= "Z"


def new(config):
    own, parent, children = config["id"], config.get("parent"), dict(config.get("children", {}))
    if (not _valid_id(own) or parent == own or parent is not None and not _valid_id(parent)
            or own in children or parent in children
            or not all(_valid_id(peer) and type(size) is int and 1 <= size < MAX_NODES
                       for peer, size in children.items())
            or 1 + sum(children.values()) > MAX_NODES):
        raise ValueError("invalid fixed-tree configuration")
    return {
        "parent": parent, "children": children, "epoch": None, "status": "idle",
        "partial": {}, "sample": 0, "result": None,
    }


def _missing(state):
    return sorted(state["children"].keys() - state["partial"].keys())


def _finish(state):
    if _missing(state):
        return []
    total = state["sample"] + sum(s for s, _ in state["partial"].values())
    count = 1 + sum(c for _, c in state["partial"].values())
    state["result"] = {"sum": total, "count": count}
    state["status"] = "complete"
    frame = {"type": "aggregate", "epoch": state["epoch"], **state["result"]}
    if state["parent"] is None:
        return [{"kind": "result", "epoch": state["epoch"], **state["result"]}]
    return [{"kind": "send", "to": state["parent"], "frame": frame}]


def _expire(state):
    state["status"] = "incomplete"
    return [{"kind": "incomplete", "epoch": state["epoch"], "missing": _missing(state)}]


def step(state, event):
    kind = event["kind"]
    if kind == "open":
        epoch, sample = event["epoch"], event["sample"]
        if (type(epoch) is not int or not 0 <= epoch <= MAX_EPOCH
                or type(sample) is not int or not MIN_SAMPLE <= sample <= MAX_SAMPLE
                or state["epoch"] is not None and epoch <= state["epoch"]):
            return []
        actions = _expire(state) if state["status"] == "open" else []
        state.update(epoch=epoch, sample=sample, partial={}, result=None, status="open")
        return actions + _finish(state)
    if state["status"] != "open":
        return []
    if kind == "close" and event["epoch"] == state["epoch"]:
        return _expire(state)
    if kind != "receive":
        return []
    frame, sender = event["frame"], event["from"]
    expected = state["children"].get(sender)
    if (expected is None or sender in state["partial"] or not isinstance(frame, dict)
            or set(frame) != {"type", "epoch", "sum", "count"} or frame["type"] != "aggregate"
            or type(frame["epoch"]) is not int or frame["epoch"] != state["epoch"]
            or type(frame["count"]) is not int or frame["count"] != expected
            or type(frame["sum"]) is not int or not expected * MIN_SAMPLE <= frame["sum"] <= expected * MAX_SAMPLE):
        return []
    state["partial"][sender] = (frame["sum"], expected)
    return _finish(state)


def observe(state):
    return {
        "epoch": state["epoch"], "status": state["status"], "result": state["result"],
        "missing": _missing(state) if state["status"] in ("open", "incomplete") else [],
    }


if __name__ == "__main__":
    from .replay import main_for

    main_for("tag-aggregation")
