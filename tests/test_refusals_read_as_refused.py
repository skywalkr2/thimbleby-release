"""Two states that read as done or open when they were not (S-1075): a changeset whose every op was refused is recorded
as rejected, never applied; a run held at the data-level gate on a restricted record keeps the record's real level."""

from __future__ import annotations

from engine.plugin_api.testing import plugin_workspace
from tests.addon_proof_fixture import PUB, chapter


def test_a_changeset_whose_only_op_was_refused_says_so_and_one_that_applied_something_still_says_applied(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        made = chapter(ws)
        ws.store.plugins.disable("proof-pub", "turned off by the person")
        waiting = ws.apply([{"op": "proof-pub/add-chapter", "title": "Two"}])
        assert waiting.status == "rejected" and waiting.refused
        stored = [c.data for c in ws.view("proof-pub").list("changeset")]
        assert [(c["status"], [o["status"] for o in c["ops"]]) for c in stored] == [
            ("applied", ["applied"]),
            ("rejected", ["refused"]),
        ]
        assert [c.id for c in ws.view("proof-pub").list("proof-pub/chapter")] == [made.id]


def test_a_run_held_for_its_data_level_shows_the_level_of_the_record_it_is_about(tmp_path):
    with plugin_workspace(PUB, root=tmp_path) as ws:
        made = chapter(ws)
        ws.cfg.ai.providers["stub"].allowed_data = ["open", "internal"]
        asked = ws.ask("proof-pub/draft-chapter", answer=lambda task: "A draft.", about=("proof-pub/chapter", made.id))
        request = ws.view("proof-pub").get("request", asked.request).data
        assert request["cause"]["kind"] == "data_level" and request["cause"]["level"] == "restricted"
        assert request["provenance"]["level"] == "restricted"
