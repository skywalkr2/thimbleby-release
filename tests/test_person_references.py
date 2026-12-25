"""The table of references is whole (S-1775): every place a core record holds a person's id is in it, however deep and
in a map's keys too, so what repoints, checks or forgets a person by that table reaches all of it."""

from __future__ import annotations

import re
import types
import typing

import pytest
from pydantic import BaseModel

from engine.records import REFERENCES, REGISTRY, ref_fields, values_at
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, DEMO_B

#: Words in a field's description that say it holds the id of a person.
SAYS_A_PERSON = re.compile(
    r"\b(ids? of the (person\b(?!'s)|people\b)|person ids?|as a person id"
    r"|the person's id|by person id|the ids of the people|a person id mapped)\b",
    re.IGNORECASE,
)
#: Places whose words speak of a person's id, or that held one in the sample workspaces, and are not references.
NOT_REFERENCES = {
    (
        "question",
        "resolves",
    ): "a free object only the question that made it reads; a join replaces an id in it by value",
    ("question", "would_change"): "a free object only the question that made it reads; replaced by value",
    ("watch_run", "authorization{}"): "who let a read start: history, and always the person themselves, who is never "
    "joined into someone else",
    ("question", "key"): "a key worked out from whom it is for; a join works it out again",
}


def fields(model: type[BaseModel], prefix: str = ""):
    """Every field of a model, however deep, as (path, description, whether it can hold text): a list's items as
    `name[]`, a map's keys as `name{}`."""
    for name, info in model.model_fields.items():
        yield from _of(info.annotation, f"{prefix}{name}", info.description or "")


def _of(note, path: str, said: str):
    note = getattr(note, "__value__", note)
    origin, args = typing.get_origin(note), typing.get_args(note)
    if origin is typing.Annotated:
        yield from _of(args[0], path, said)
    elif origin in (typing.Union, types.UnionType):
        for arg in args:
            yield from _of(arg, path, said)
    elif origin in (list, tuple, set, frozenset):
        for arg in args:
            yield from _of(arg, f"{path}[]", said)
    elif origin is dict:
        yield f"{path}{{}}", said
    elif isinstance(note, type) and issubclass(note, BaseModel):
        yield from fields(note, f"{path}.")
    elif note is str:
        yield path, said


def test_every_field_that_says_it_holds_a_person_is_in_the_table():
    missing = []
    for kind, model in REGISTRY.items():
        known = {p for p, target in REFERENCES.get(kind, []) if target == "person"}
        for path, said in fields(model):
            if SAYS_A_PERSON.search(said) and path not in known and (kind, path) not in NOT_REFERENCES:
                missing.append(f"{kind}.{path}: {said[:90]}")
    assert missing == []


def test_the_walk_sees_a_list_a_map_and_a_nested_part():
    class Inner(BaseModel):
        by: str

    class Outer(BaseModel):
        many: list[Inner]
        told: dict[str, str]
        one: str | None

    assert [p for p, _ in fields(Outer)] == ["many[].by", "told{}", "one"]


@pytest.mark.parametrize("template", [DEMO_A, DEMO_B], ids=["a", "b"])
def test_no_saved_person_id_is_outside_the_table(tmp_path, template):
    ws = init_workspace(tmp_path / "ws", template=template, git=False)
    store = Store(ws.db_path, cfg=ws.config(env={}))
    try:
        view = store.read()
        people = {p.id for p in view.list("person", include_deleted=True)}
        assert people
        missing = set()
        for kind in REGISTRY:
            known = {p for p, target in REFERENCES.get(kind, []) if target == "person"}
            for record in view.list(kind, include_deleted=True):
                covered = {v for p in known for v in values_at(record.data, p)}
                for path, value in _held(record.data):
                    if value in people and value not in covered and path != "id" and (kind, path) not in NOT_REFERENCES:
                        missing.add(f"{kind}.{path}")
        assert missing == set()
    finally:
        store.close()


def _held(value, path: str = ""):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield f"{path}{{}}", key
            yield from _held(inner, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for inner in value:
            yield from _held(inner, f"{path}[]")


def test_every_path_in_the_table_is_a_field_marked_for_what_it_holds():
    """A path that names no field would read nothing and say nothing about it."""
    for kind, refs in REFERENCES.items():
        if (model := REGISTRY.get(kind)) is None:
            continue
        real = {p for p, _ in fields(model)}
        assert {p for p, target in refs if target == "person"} <= real, kind
        assert {(p, t) for p, t in ref_fields(model) if t == "person"} <= set(refs), kind
