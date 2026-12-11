"""Three-step 6P-style ADD on a fixed pair of nodes.

RFC 8480 Sections 3.3.2, 3.4.4 and 3.4.6.2 describe candidate selection,
timeouts and inconsistency detection. This example uses custom frames
and one cell: initiator TX complements responder RX. In the absence of
a link-layer acknowledgment event, the initiator installs its cell when
requesting CONFIRM. A lost final frame can leave a one-sided schedule.
A paired maintenance reset clears this link's cells at both ends and
requires a strictly newer session. No real TSCH execution is claimed.

Wire: tag (0xD8 request, 0xD9 offer, 0xDA confirmation), then generation,
sequence, slot and channel, all u8. A request has zero slot and channel.
Each link reserves at most one transaction and holds up to four cells.
Slot offsets are 0..31 and channel offsets 0..15. Candidate order is
ascending slot then channel. A sequence advances when a transaction
completes or its local timeout is served; sequence 255 disables ADD
until paired maintenance. Session generations increase without wrapping.
The slot event simulates a 32-slot frame and 16-channel hopping list
without attempting radio reservation or time synchronization.
"""

from dataclasses import dataclass, field


REQUEST, OFFER, CONFIRM = 0xD8, 0xD9, 0xDA
MAX_CELLS = 4


def valid_cell(cell):
    return (
        isinstance(cell, (list, tuple)) and len(cell) == 2
        and all(type(value) is int for value in cell)
        and 0 <= cell[0] < 32 and 0 <= cell[1] < 16
    )


def decode(frame):
    if (not isinstance(frame, list) or len(frame) != 5
            or any(type(value) is not int or not 0 <= value <= 255 for value in frame)):
        return None
    tag, generation, sequence, slot, channel = frame
    cell = (slot, channel)
    if tag == REQUEST and cell == (0, 0) or tag in (OFFER, CONFIRM) and valid_cell(cell):
        return tag, generation, sequence, cell
    return None


@dataclass
class Link:
    peer: str
    initiator: bool
    candidates: tuple
    interval: int
    generation: int = 0
    sequence: int = 0
    deadline: int | None = None
    offer: tuple | None = None
    cells: list[tuple] = field(default_factory=list)

    def send(self, tag, cell=(0, 0)):
        return {"kind": "send", "to": self.peer, "frame": [
            tag, self.generation, self.sequence, *cell,
        ]}

    def timer(self, at):
        self.deadline = at + self.interval
        return {"kind": "timer", "at": self.deadline, "event": {
            "kind": "timer", "generation": self.generation, "sequence": self.sequence,
        }}

    def finish(self):
        self.deadline = self.offer = None
        self.sequence += 1

    def free(self, cell):
        return len(self.cells) < MAX_CELLS and all(row[0] != cell[0] for row in self.cells)


def new(config):
    cells = config.get("candidates", [])
    generation = config.get("generation", 0)
    interval = config.get("timeout", 10)
    if len(cells) > 32 or not all(valid_cell(cell) for cell in cells):
        raise ValueError("invalid candidate table")
    if not 0 <= generation <= 255 or not 1 <= interval <= 65535:
        raise ValueError("invalid session generation or timeout")
    return Link(config["peer"], config["role"] == "tx", tuple(sorted(map(tuple, cells))), interval, generation)


def step(link, event):
    kind = event["kind"]
    if kind == "slot":
        asn = event["asn"]
        if type(asn) is not int or not 0 <= asn < 2**40:
            return []
        return [{"kind": "cell-opportunity", "direction": "tx" if link.initiator else "rx",
                 "slot": slot, "channel": (asn + offset) % 16}
                for slot, offset in link.cells if asn % 32 == slot]
    if kind == "maintenance":
        generation = event["generation"]
        if type(generation) is int and link.generation < generation <= 255:
            link.generation = generation
            link.sequence = 0
            link.deadline = link.offer = None
            link.cells.clear()
        return []
    if kind == "timer":
        if (link.deadline is not None and event["at"] >= link.deadline
                and event.get("generation") == link.generation
                and event.get("sequence") == link.sequence):
            link.finish()
            return [{"kind": "timeout"}]
        return []
    if link.sequence == 255:
        return []
    if kind == "add" and link.initiator and link.deadline is None and len(link.cells) < MAX_CELLS:
        return [link.send(REQUEST), link.timer(event["at"])]
    if kind != "receive" or event.get("from") != link.peer:
        return []
    frame = decode(event.get("frame"))
    if frame is None:
        return []
    tag, generation, sequence, cell = frame
    if (generation, sequence) != (link.generation, link.sequence):
        return []
    if link.deadline is not None and event["at"] >= link.deadline:
        return []
    if not link.initiator and tag == REQUEST:
        if link.offer is not None:
            return [link.send(OFFER, link.offer)]
        for candidate in link.candidates:
            if link.free(candidate):
                link.offer = candidate
                return [link.send(OFFER, candidate), link.timer(event["at"])]
        return []
    if link.initiator and tag == OFFER and link.deadline is not None and link.free(cell):
        actions = [link.send(CONFIRM, cell), {"kind": "installed", "direction": "tx", "cell": list(cell)}]
        link.cells.append(cell)
        link.finish()
        return actions
    if not link.initiator and tag == CONFIRM and cell == link.offer:
        link.cells.append(cell)
        link.finish()
        return [{"kind": "installed", "direction": "rx", "cell": list(cell)}]
    return []


def observe(link):
    return {"generation": link.generation, "sequence": link.sequence,
            "pending": link.deadline is not None, "cells": [
                {"direction": "tx" if link.initiator else "rx", "slot": slot, "channel": channel}
                for slot, channel in link.cells
            ]}


if __name__ == "__main__":
    from .replay import main_for

    main_for("sixp-schedule")
