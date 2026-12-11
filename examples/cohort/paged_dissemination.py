"""Deluge-style advertisement/request/data with page CRCs, Hui & Culler §3.

https://doi.org/10.1145/1031495.1031506
One trusted publisher keeps a single versioned object with at most four
pages of at most four one-byte chunks. A receiver keeps only its newest
manifest and stages bytes in RAM. No version rollover, page reuse, epidemic
relaying, activation, or persistent storage. CRC-16/CCITT-FALSE detects
accidental corruption subject to collisions; it provides no authentication.
Directed requests carry a missing-chunk bitmask for the oldest incomplete page.
"""

from binascii import crc_hqx
from dataclasses import dataclass, field


MAX_PAGES = MAX_CHUNKS = 4
MAX_VERSION = 65535


def bounded(value, low, high):
    return type(value) is int and low <= value <= high


def page_crc(page):
    return crc_hqx(bytes(page), 0xffff)


@dataclass
class Transfer:
    node: str
    publisher: str
    version: int = 0
    lengths: list[int] = field(default_factory=list)
    checksums: list[int] = field(default_factory=list)
    chunks: list[list[int | None]] = field(default_factory=list)
    validated: set[int] = field(default_factory=set)


def new(config):
    state = Transfer(config['id'], config['publisher'])
    if state.node != state.publisher:
        return state
    pages, version = config['pages'], config['version']
    if (not bounded(version, 1, MAX_VERSION) or not 1 <= len(pages) <= MAX_PAGES
            or any(not 1 <= len(page) <= MAX_CHUNKS or any(not bounded(value, 0, 255) for value in page)
                   for page in pages)):
        raise ValueError('invalid publisher object')
    state.version = version
    state.lengths = [len(page) for page in pages]
    state.checksums = [page_crc(page) for page in pages]
    state.chunks = [list(page) for page in pages]
    state.validated = set(range(len(pages)))
    return state


def publisher_step(state, event):
    if event['kind'] == 'announce':
        frame = {'type': 'manifest', 'version': state.version, 'lengths': state.lengths.copy(),
                 'checksums': state.checksums.copy()}
        return [{'kind': 'broadcast', 'frame': frame}]
    frame = event.get('frame', {})
    page, missing = frame.get('page'), frame.get('missing')
    if (event['kind'] != 'receive' or frame.get('type') != 'request'
            or frame.get('version') != state.version or not bounded(page, 0, len(state.chunks) - 1)
            or not bounded(missing, 1, (1 << state.lengths[page]) - 1)):
        return []
    return [{'kind': 'send', 'to': event['from'], 'frame': {'type': 'chunk', 'version': state.version,
              'page': page, 'index': index, 'byte': value}}
            for index, value in enumerate(state.chunks[page]) if missing & (1 << index)]


def receiver_chunk(state, frame):
    page, index, value = frame.get('page'), frame.get('index'), frame.get('byte')
    if (frame.get('version') != state.version or not bounded(page, 0, len(state.chunks) - 1)
            or page in state.validated or not bounded(index, 0, state.lengths[page] - 1)
            or not bounded(value, 0, 255) or state.chunks[page][index] is not None):
        return []
    chunks = state.chunks[page]
    chunks[index] = value
    if None in chunks:
        return []
    if page_crc(chunks) != state.checksums[page]:
        state.chunks[page] = [None] * state.lengths[page]
        return [{'kind': 'page-rejected', 'version': state.version, 'page': page}]
    state.validated.add(page)
    actions = [{'kind': 'page-validated', 'version': state.version, 'page': page}]
    if len(state.validated) == len(state.chunks):
        actions.append({'kind': 'staged', 'version': state.version, 'pages': len(state.chunks)})
    return actions


def step(state, event):
    if state.node == state.publisher:
        return publisher_step(state, event)
    if event['kind'] == 'timer':
        for page, chunks in enumerate(state.chunks):
            if page not in state.validated:
                missing = sum(1 << index for index, value in enumerate(chunks) if value is None)
                return [{'kind': 'send', 'to': state.publisher, 'frame': {'type': 'request', 'version': state.version,
                          'page': page, 'missing': missing}}]
        return []
    if event['kind'] != 'receive' or event.get('from') != state.publisher:
        return []
    frame = event.get('frame', {})
    if frame.get('type') == 'chunk':
        return receiver_chunk(state, frame)
    version, lengths, checksums = frame.get('version'), frame.get('lengths'), frame.get('checksums')
    if (frame.get('type') == 'manifest' and bounded(version, state.version + 1, MAX_VERSION)
            and isinstance(lengths, list) and isinstance(checksums, list)
            and 1 <= len(lengths) == len(checksums) <= MAX_PAGES
            and all(bounded(length, 1, MAX_CHUNKS) for length in lengths)
            and all(bounded(checksum, 0, 65535) for checksum in checksums)):
        state.version = version
        state.lengths, state.checksums = lengths.copy(), checksums.copy()
        state.chunks = [[None] * length for length in lengths]
        state.validated.clear()
    return []


def observe(state):
    return {'version': state.version, 'validated': sorted(state.validated),
            'staged': bool(state.chunks) and len(state.validated) == len(state.chunks)}


if __name__ == '__main__':
    from .replay import main_for
    main_for('paged-dissemination')
