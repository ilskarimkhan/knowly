"""Bounded, short-lived per-account navigation timings; no message content."""

import time
from collections import OrderedDict, deque

_samples = OrderedDict()
TTL = 600


def prune():
    cutoff = time.monotonic() - TTL
    for user in list(_samples):
        rows = _samples[user]
        while rows and rows[0][0] < cutoff:
            rows.popleft()
        if not rows:
            del _samples[user]


def record(user, view, timings):
    prune()
    rows = _samples.pop(user, deque(maxlen=30))
    rows.append((time.monotonic(), {"view": view, **{k: round(v, 1) for k, v in timings.items()}}))
    _samples[user] = rows
    while len(_samples) > 256:
        _samples.popitem(last=False)


def recent(user):
    prune()
    return [dict(row) for _, row in _samples.get(user, ())]
