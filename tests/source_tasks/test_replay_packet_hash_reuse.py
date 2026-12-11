"""A full saved-paper replay hashes each assertion packet at most once."""
from collections import Counter
import importlib

from tests.source_tasks.test_budgeted_replay import frozen, generated  # noqa: F401
from validator.scientific_result_v1.source_tasks.contracts import AssertionPacket


def test_full_replay_reuses_packet_digest_without_changing_receipt(frozen, monkeypatch):
    module = importlib.import_module('validator.scientific_result_v1.source_tasks.replay')
    store, receipt = frozen
    counts = Counter()
    original = module.canonical

    def measured(value):
        if isinstance(value, AssertionPacket):
            counts[id(value)] += 1
        return original(value)

    monkeypatch.setattr(module, 'canonical', measured)
    replayed = module.replay(store, store.put(receipt))
    assert replayed == receipt
    assert counts, 'The fixture must exercise assertion/verdict verification'
    assert max(counts.values()) == 1
