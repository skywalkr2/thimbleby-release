"""Every batch of the assistant's work as a line, for tests about the batch itself. Today leaves out a batch that holds
only what was done (what the assistant did lists it), so these read Today with that one rule set aside."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

from engine import review_batches, today_queue
from engine.today_queue import queue


@contextmanager
def every_one():
    """Today read with the batches that hold only what was done among its lines."""
    whole = today_queue._Requests

    def requests(reader, held_changes, leaving_looked_over=False):
        return whole(reader, held_changes)

    with (
        patch.object(review_batches, "only_done", lambda outcome: False),
        patch.object(today_queue, "_Requests", requests),
    ):
        yield


def every_batch(ws, store, cfg, now):
    """Today's lines, the batches that hold only what was done among them."""
    with every_one():
        return queue(ws, store, cfg, now)


def listed(client, base):
    """The same, as the screen reads them."""
    with every_one():
        return client.get(f"{base}/today/queue").json()
