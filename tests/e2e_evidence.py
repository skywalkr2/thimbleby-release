"""What the evidence-links server is seeded with (`tests/e2e_server.py --evidence`), apart from the server so a test
can read it without starting one: a saved input with a passage, a quick Ask whose answer quotes that passage (with one
line that rests on the guide and one on a to-do of the workspace's own), a second answer that quotes an input whose
content was forgotten, and one that quotes an input whose text was removed. Each answer is already read, so Today holds
no line for it. Nothing here is read from a real service."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from engine.storage import WriteContext

QUOTE = "confirm the headcount by Friday"
SOURCE_TEXT = (
    "Thanks for the call. The venue is booked for the second Thursday of the month. "
    f"Please {QUOTE}, and tell us about any dietary needs. Parking is at the rear."
)
SOURCE_TITLE = "Venue booking confirmation"
FORGOTTEN_QUOTE = "the keys are with the caretaker"
REMOVED_QUOTE = "the rota changes next month"
QUESTIONS = {
    "cited": "Who is confirming the venue?",
    "forgotten": "Where are the keys kept?",
    "removed": "When does the rota change?",
}


def seed_evidence(ws, store) -> dict:
    ctx = WriteContext(actor="pm", trust="trusted", op="e2e.evidence")
    now = datetime.now(UTC).isoformat()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)

    def text_file(text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
        return digest

    def source(tx, title: str, text: str) -> str:
        return tx.create(
            "source",
            {
                "received_at": now,
                "kind": "pasted",
                "title": title,
                "content_hash": text_file(text),
                "trust": "untrusted",
            },
            ctx,
        ).id

    def ask(tx, question: str, text: str, cites: list[dict]) -> str:
        request = tx.create(
            "request",
            {
                "task": "ask",
                "note": question,
                "origin": "pm",
                "state": "done",
                "waiting": "",
                "created_at": now,
                "dismissed": True,
            },
            ctx,
        )
        tx.create("answer", {"request": request.id, "text": text, "cites": cites}, ctx)
        return request.id

    todo = min((a for a in store.read().list("action") if a.data["status"] == "open"), key=lambda a: a.id)
    with store.transaction() as tx:
        good = source(tx, SOURCE_TITLE, SOURCE_TEXT)
        gone = source(tx, "Caretaker note", f"Remember that {FORGOTTEN_QUOTE}.")
        lost = source(tx, "Rota note", f"Heads up: {REMOVED_QUOTE}.")
        asks = {
            "cited": ask(
                tx,
                QUESTIONS["cited"],
                "You are, by Friday.",
                [
                    {"quote": QUOTE, "source": good},
                    {"quote": "Backups run on a schedule", "source": "help", "place": "guide"},
                    {"quote": todo.data["text"], "source": "help", "record": {"kind": "action", "id": todo.id}},
                ],
            ),
            "forgotten": ask(
                tx, QUESTIONS["forgotten"], "With the caretaker.", [{"quote": FORGOTTEN_QUOTE, "source": gone}]
            ),
            "removed": ask(tx, QUESTIONS["removed"], "Next month.", [{"quote": REMOVED_QUOTE, "source": lost}]),
        }
    # The forgotten input is blanked as forgetting a person blanks what came from them; the other loses its saved
    # text as a retention sweep removes it.
    held = store.read().get("source", gone)
    with store.transaction() as tx:
        tx.update(
            "source",
            gone,
            {"title": "", "content_hash": "", "url": None, "author": None},
            ctx,
            read_version=held.version,
        )
    digest = store.read().get("source", lost).data["content_hash"]
    (ws.sources_dir / f"{digest}.txt").unlink()
    return {
        "quote": QUOTE,
        "todo": {"id": todo.id, "text": todo.data["text"]},
        "source_title": SOURCE_TITLE,
        "source_text": SOURCE_TEXT,
        "forgotten_quote": FORGOTTEN_QUOTE,
        "removed_quote": REMOVED_QUOTE,
        "questions": QUESTIONS,
        "sources": {"cited": good, "forgotten": gone, "removed": lost},
        "asks": asks,
    }
