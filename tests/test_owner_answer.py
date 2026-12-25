from engine.applier import apply_as_person
from engine.names import People
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records

_W = WriteContext(actor="pm", trust="trusted", op="test")


def test_a_pick_an_owner_answer_is_kept_by_name_not_by_id(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    people = People(store, cfg)
    other = next(p for p in fixture_records(DEMO_B, "person") if p["id"] != people.pm)
    with store.transaction() as tx:
        action = tx.create("action", {"text": "Send the letters", "owners": [], "status": "held", "due": None}, _W)
        question = tx.create(
            "question",
            {
                "to": people.pm,
                "title": "Who owns it?",
                "status": "open",
                "resolves": {"kind": "owner", "action": action.id},
            },
            _W,
        )
    apply_as_person(store, cfg, [{"op": "action.owners", "id": action.id, "owners": [other["id"]]}], "Picked")
    answer = store.read().get("question", question.id).data
    assert answer["status"] == "answered"
    assert answer["answer"] == other["full_name"]
    assert other["id"] not in answer["answer"]
    store.close()
