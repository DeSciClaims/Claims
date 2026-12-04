"""Explicit judging clocks; unbounded policy never serializes infinity as JSON."""
import math
import time

from .store import Conflict


def unbounded(controls):
    return (controls or {}).get('judging_deadline_policy') == 'unbounded_v1'


def generation_deadline(store, key, binding, *, timeout):
    if timeout is not None:
        return store.generation(key, binding, timeout=timeout)[1]
    head_key = 'unbounded-judging-clock:' + key
    head = store.head(head_key)
    if head is None:
        value = {'kind': 'claims_unbounded_judging_clock_v1', 'binding': binding,
                 'activated_at': time.time(), 'deadline': None}
        ref = store.put(value)
        try:
            store.advance(head_key, None, ref.sha256)
            head = ref.sha256
        except Conflict:
            head = store.head(head_key)
    import json
    value = json.loads(store.get_blob(head))
    if (value.get('kind') != 'claims_unbounded_judging_clock_v1'
            or value.get('binding') != binding or value.get('deadline') is not None):
        raise Conflict('Judging clock policy or binding changed')
    return math.inf


def remaining_timeout(deadline):
    """Future.wait uses None for unlimited waiting; infinity overflows on some OSes."""
    return None if math.isinf(deadline) else max(.01, deadline - time.time())
