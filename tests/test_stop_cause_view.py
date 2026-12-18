"""A stopped request's cause on What changed: one the screen has no single action for is not drawn, never an error."""

from api.routes import _cause_view


def _stopped(cause):
    return {"state": "needs_you", "cause": cause}


def test_a_cause_with_an_action_is_shown():
    shown = _cause_view(_stopped({"kind": "data_level", "level": "restricted", "accounts": ["main/standard"]}))
    assert shown is not None and shown.kind == "data_level" and shown.account == "main"
    assert _cause_view(_stopped({"kind": "no_person"})).kind == "no_person"


def test_a_request_stopped_for_having_no_ai_account_is_not_an_error_on_the_screen():
    """S-0375 (X60): what changed answered 500 for a request that stopped because no AI account was set up."""
    for kind in ("no_account", "paused", "retry", "offline", "identity", "no_fit"):
        assert _cause_view(_stopped({"kind": kind})) is None


def test_a_stop_for_a_level_says_why_the_material_is_at_that_level():
    """S-1196: a request on a side whose level it carries is stopped because of that side, named; one the person
    marked is stopped because they chose it; the same reasons the hand-in form gives."""
    import tempfile
    from pathlib import Path

    from engine import sides
    from engine.storage import Store
    from engine.workspace import init_workspace

    with tempfile.TemporaryDirectory() as folder:
        ws = init_workspace(Path(folder) / "ws", git=False)
        cfg = ws.config(env={})
        store = Store(ws.db_path, cfg=cfg)
        try:
            side = sides.only_side(store.read(), cfg)
            cause = {"kind": "data_level", "level": "restricted", "accounts": ["main/standard"]}
            on_side = _cause_view(
                {**_stopped(cause), "provenance": {"sides": [side], "level": "restricted"}}, store.read(), cfg
            )
            assert (on_side.because, on_side.side_name) == ("side", sides.side_name_of(store.read(), cfg, side))
            marked = _cause_view({**_stopped(cause), "sensitivity": "restricted"}, store.read(), cfg)
            assert (marked.because, marked.side_name) == ("chosen", None)
            assert _cause_view(_stopped(cause), store.read(), cfg).because is None
        finally:
            store.close()
