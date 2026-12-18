# ruff: noqa: F811
"""A message the person copied and sent from their own mail leaves its question or to-do unsent (nothing in the app
marks it), but the sent message matched to the copy is still linked on the Follow-ups row (S-0956, design 6.35). The
link is the very message the match recorded; a copy no sent message matched shows none."""

from __future__ import annotations

from datetime import timedelta

from engine import sent_version
from tests.test_sent_version import _TEST, EDITOR, NOW, api, sent  # noqa: F401  (api is the fixture)

COPIED = {
    "question": "Could you confirm which printer slot the interior proofs are booked into for the first week?",
    "action": "Please send the cover designer the corrected trim sizes and the bleed measurements by Thursday.",
    "lost_question": "Is the dedication page ready to go to layout, or does the author still want to change it?",
    "lost_action": "Remember to upload the final ebook metadata sheet to the distributor's account.",
}


def _items(store, cfg):
    """An unsent question and a never-told to-do for the editor, each with a copy, plus a second pair whose copy no
    sent message will match."""
    pm = cfg.workspace.user.person
    ids = {}
    with store.transaction() as tx:
        for name, text in COPIED.items():
            if name.endswith("question"):
                made = tx.create("question", {"to": EDITOR["id"], "title": text, "kind": "question"}, _TEST)
                refs = {"questions": [made.id], "actions": []}
            else:
                made = tx.create(
                    "action", {"text": text, "owners": [{"person": EDITOR["id"]}], "status": "open"}, _TEST
                )
                refs = {"questions": [], "actions": [made.id]}
            copy = tx.create(
                "copy",
                {
                    "kind": "follow_up",
                    "person": EDITOR["id"],
                    "text": text,
                    "at": (NOW - timedelta(hours=5)).isoformat(),
                    **refs,
                },
                _TEST,
            )
            ids[name] = (made.id, copy.id)
    assert pm
    return ids


def _rows(client):
    mine = [s for s in client.get("/api/followups").json() if s["person"] == EDITOR["id"]]
    return {r["id"]: r for s in mine for r in (*s["questions"], *s["actions"], *s["later_actions"])}


def test_a_copied_never_sent_question_and_to_do_link_to_the_exact_message_matched_and_an_unmatched_copy_links_none(api):
    ids = _items(api.store, api.cfg)
    env = (api.ws, api.cfg, api.store)
    # The matching messages, and a decoy to the same person that matches no copy, all in the sent folder.
    for_question = sent(env, to=EDITOR, body=COPIED["question"], at=NOW - timedelta(hours=4))
    for_action = sent(env, to=EDITOR, body=COPIED["action"], at=NOW - timedelta(hours=3))
    decoy = sent(
        env,
        to=EDITOR,
        body="Thanks for the lovely lunch last week, see you at the launch party.",
        at=NOW - timedelta(hours=2),
    )
    matched = sent_version.match_sent(api.ws, api.store, api.cfg, NOW)
    assert sorted(matched) == sorted([ids["question"][1], ids["action"][1]])
    by_copy = {c.id: c.data["sent_source"] for c in api.store.read().list("copy")}
    assert by_copy[ids["question"][1]] == for_question and by_copy[ids["action"][1]] == for_action
    assert by_copy[ids["lost_question"][1]] is None and by_copy[ids["lost_action"][1]] is None
    assert decoy not in by_copy.values()

    rows = _rows(api)
    for name, source in (("question", for_question), ("action", for_action)):
        row = rows[ids[name][0]]
        assert row["status"] == "open" if name == "question" else row["told"] is None  # never marked sent or told
        assert row["sent_message"]["kind"] == "source" and row["sent_message"]["source"] == source
