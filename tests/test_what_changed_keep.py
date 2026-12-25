"""What changed says what a person did with something learned (S-1261, S-1976): the row names the entry, the item has no
stored field name or structured value on it, and every field a person's edit can carry has a label on screen."""

from __future__ import annotations

import json
from pathlib import Path

from engine import knowledge
from engine.records import REGISTRY
from tests.test_knowledge_records import app, entry_of, learned  # noqa: F401  (the fixture and its helpers)

_GLOSSARY = {
    "op": "glossary.add",
    "text": "Buttondown: the newsletter service",
    "term": "Buttondown",
    "meaning": "a service",
}
_WORDING = json.loads((Path(__file__).parent.parent / "web/src/wording/en.json").read_text(encoding="utf-8"))
_INTERNAL = {"id", "stage", "ext"}


def _taken_out_row(client, store, cfg, op):
    entry_id = learned(store, cfg, op)
    body = {"read_version": entry_of(client, entry_id)["version"]}
    done = client.post(f"/api/knowledge/{entry_id}/wrong", json=body)
    assert done.status_code == 200, done.text
    row = next(
        c
        for c in client.get("/api/changes").json()
        if c["changeset"] and c["changeset"]["id"] == done.json()["changeset"]
    )
    return row, client.get(f"/api/changes/{row['id']}").json()


def test_a_word_taken_out_is_named_in_its_row_and_its_item_has_no_field_names_or_structured_values(app):  # noqa: F811
    client, store, cfg, _ = app
    row, detail = _taken_out_row(client, store, cfg, _GLOSSARY)
    assert "“Buttondown”" in row["note"] and "“Buttondown”" in row["title"]["topic"]
    op = detail["changeset"]["ops"][0]
    assert op["title"] == "Buttondown" and "discard_reason" not in op["title"]


def test_a_long_entry_is_named_by_its_first_words(app):  # noqa: F811
    client, store, cfg, _ = app
    text = "Questions about work another team owns wait for an impact check before anyone is asked."
    row, _ = _taken_out_row(client, store, cfg, {"op": "lesson.add", "text": text})
    assert "“Questions about work another team owns…”" in row["note"]


def test_every_field_a_persons_edit_can_carry_has_a_label_on_screen():
    kinds = ("action", "question", "fact", "note", *knowledge.KINDS)
    missing = sorted(
        f"{kind}.{name}"
        for kind in kinds
        for name in REGISTRY[kind].model_fields
        if name not in _INTERNAL and f"field.{name}" not in _WORDING
    )
    assert not missing, f"fields with no `field.<name>` label in the wording sheet: {missing}"
