"""A workspace with four sides whose content can be told apart, for the trust-boundary tests.

Personal, one job and two businesses each hold an open action, a question, a person and a lesson whose words carry a
token of its own side. A general lesson (written by the person for no project) carries a fifth token. One saved
mail source, marked restricted, serves Personal. Tests read the tokens and ids from here and write none out.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from engine.storage import WriteContext
from tests.test_many_sides import add_side
from tests.test_sides import BUSINESS_ID, PERSONAL_ID, base, env  # noqa: F401  (the fixtures `four` builds on)

PERSONAL_TOKEN = "PERSONAL-TOKEN"
JOB_TOKEN = "JOB-TOKEN"
BIZA_TOKEN = "BIZA-TOKEN"
BIZB_TOKEN = "BIZB-TOKEN"
GENERAL_TOKEN = "GENERAL-TOKEN"
TOKENS = {"personal": PERSONAL_TOKEN, "job": JOB_TOKEN, "biza": BIZA_TOKEN, "bizb": BIZB_TOKEN}
TODAY = datetime(2026, 10, 19, 9, 0, tzinfo=UTC).date()
_T = WriteContext(actor="pm", trust="trusted", op="test.trust")


def make(store, record_kind: str, /, **data) -> str:
    with store.transaction() as tx:
        return tx.create(record_kind, data, _T).id


def other_tokens(side: str) -> list[str]:
    return [token for name, token in TOKENS.items() if name != side]


@pytest.fixture
def four(env):  # noqa: F811
    """The workspace, its four sides and, for each, the ids of what it holds."""
    ws, cfg, store = env
    me = cfg.workspace.user.person
    ids = {
        "personal": PERSONAL_ID,
        "biza": BUSINESS_ID,
        "job": add_side(env, "Day Job", "job"),
        "bizb": add_side(env, "Second Trade", "business"),
    }
    kept = {"origin": "person", "learned_at": datetime.now(UTC).isoformat(), "kept_by": me}
    held: dict[str, SimpleNamespace] = {}
    for side, token in TOKENS.items():
        project = ids[side]
        source = make(
            store,
            "source",
            received_at="2026-10-19T09:00:00+00:00",
            kind="mail",
            title=f"mail for {token}",
            content_hash=side.ljust(64, "0"),
            trust="untrusted",
            sensitivity="internal",
            projects=[project],
        )
        held[side] = SimpleNamespace(
            project=project,
            source=source,
            action=make(store, "action", text=f"{token} open action", owners=[{"person": me}], project=project),
            question=make(store, "question", to=me, title=f"{token} open question", projects=[project]),
            person=make(store, "person", full_name=f"Pat {token}", sides=[project], name_verified=True),
            lesson=make(
                store,
                "lesson",
                text=f"{token} lesson from a message",
                status="active",
                kept_at=datetime.now(UTC).isoformat(),
                evidence={"source": source, "quote": "a line"},
                **kept,
            ),
        )
    general = make(
        store,
        "lesson",
        text=f"{GENERAL_TOKEN} lesson the person wrote",
        status="active",
        kept_at=datetime.now(UTC).isoformat(),
        **kept,
    )
    restricted = make(
        store,
        "source",
        received_at="2026-10-19T09:00:00+00:00",
        kind="mail",
        title="a restricted mailbox message",
        content_hash="r" * 64,
        trust="untrusted",
        sensitivity="restricted",
        projects=[PERSONAL_ID],
    )
    return SimpleNamespace(
        ws=ws, cfg=cfg, store=store, me=me, ids=ids, held=held, general=general, restricted=restricted
    )
