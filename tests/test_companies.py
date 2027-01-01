"""The companies the person deals with by mail stand in their list of organizations (design 5.1, 6.11): one entry for
each, with nothing lost that names it, and whoever writes for one is put under it. Everything here is made up."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import companies, contact_tally, organizations, person_memberships, sides
from engine.applier import apply_as_person, undo
from engine.config.schema import WalkthroughSettings
from engine.record_page import page
from engine.today_queue import queue
from tests.test_corrections import pm_of
from tests.test_note_beside_outside import _ENGINE, NOW, env, run, statuses, why  # noqa: F401
from tests.test_project_news import made
from tests.test_who_owes_whom import (  # noqa: F401
    ME,
    WANTED,
    WREN,
    arrives,
    ask,
    contact,
    follow_ups,
    mail,
    owed,
    post,
)

TOKEN = "a-token-for-tests"
ORDERS = "orders@fernhouse.example"
SALES = "sales@fernhouse.example"
DANA = "dana.lark@fernhouse.example"
FERN = "Fern House"
WORDS = "Could you send a sample of the paper and your delivery schedule?"


@pytest.fixture
def screen(post):  # noqa: F811
    env, known = post  # noqa: F811
    ws, cfg, store = env
    app = create_app(ws, cfg, TOKEN, start_worker=False)
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    return env, known, client


def wrote(env, address: str = ORDERS, shown: str = FERN, wanted: str = WANTED, body: str = WORDS) -> str:  # noqa: F811
    """The person writes to an address and asks for something; the to-do waits on whoever has it."""
    to = f"{shown} <{address}>" if shown else address
    request = arrives(env, mail(ME, to, body), by_you=True)
    outcomes = run(env, request, [ask(address, quote=body, text=wanted)])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    return request


def listed(client) -> dict[str, dict]:
    answer = client.get("/api/organizations")
    assert answer.status_code == 200, answer.text
    return {o["name"]: o for o in answer.json()}


def add(store, kind: str, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, _ENGINE).id


def somebody(store, name: str, address: str, **more) -> str:
    return add(store, "person", full_name=name, how_to_reach={"email": [address]}, **more)


def org_of(store, person: str) -> set[str]:
    from engine.organizations import works_for

    return works_for(store.read().get("person", person).data)


def asked(env) -> list:  # noqa: F811
    _, cfg, store = env
    return [x for x in queue(env[0], store, cfg, NOW) if x.kind == "held" and "works_for" in str(x)]


# ---- the list ----


def test_a_company_i_wrote_to_stands_in_my_organizations_with_what_is_open_and_when_we_last_wrote(screen):
    env, known, client = screen  # noqa: F811
    known.append(contact(ORDERS, FERN))
    before = set(listed(client))
    request = wrote(env)
    (name,) = set(listed(client)) - before
    row = listed(client)[name]
    assert name == FERN and row["addresses"] == [ORDERS] and row["open_items"] == 1 and row["can_go"]
    entry = next(p for p in client.get("/api/people").json() if ORDERS in str(p["how_to_reach"]))
    assert entry["unlisted"] and entry["stands_for"] == row["id"]
    seen = client.get(f"/api/record-pages/{row['id']}", params={"kind": "organization"}).json()
    assert [a["text"] for a in seen["open_actions"]] == [WANTED]
    assert FERN in follow_ups(env)
    undo(env[2], made(env[2], request))
    assert set(listed(client)) == before


def test_a_company_with_no_name_is_called_by_its_own_site_and_a_second_desk_is_the_same_one(screen):
    env, known, client = screen  # noqa: F811
    role = (contact_tally.ROLE,)
    known += [contact(ORDERS, hints=role), contact(SALES, hints=role)]
    wrote(env, shown="")
    wrote(env, SALES, "", "Send the price of the blue paper", "Could you send the price of the blue paper by Friday?")
    row = listed(client)["fernhouse.example"]
    assert row["addresses"] == [ORDERS, SALES] and row["open_items"] == 2
    assert len([p for p in client.get("/api/people").json() if p["stands_for"] == row["id"]]) == 1


def test_a_company_i_have_already_is_the_same_entry(screen):
    env, known, client = screen  # noqa: F811
    known.append(contact(ORDERS, "fern house"))
    mine = add(env[2], "organization", name=FERN)
    wrote(env, shown="fern house")
    assert [o["id"] for n, o in listed(client).items() if n.casefold() == FERN.casefold()] == [mine]
    assert listed(client)[FERN]["open_items"] == 1


def test_a_name_i_give_the_company_is_the_name_its_to_dos_wait_on(screen):
    env, known, client = screen  # noqa: F811
    known.append(contact(ORDERS, FERN))
    wrote(env)
    org = listed(client)[FERN]
    assert client.post(f"/api/organizations/{org['id']}", json={"name": "Fern & Sons"}).status_code == 200
    assert "Fern & Sons" in follow_ups(env) and FERN not in follow_ups(env)


def test_whoever_only_writes_to_me_and_an_automatic_sender_stay_out(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [
        contact(ORDERS, FERN, to=0),
        contact("noreply@paper.example", "Paper Notices", hints=(contact_tally.AUTOMATED,)),
        contact(WREN, ""),
    ]
    somebody(store, "Paper Notices", "noreply@paper.example", unlisted=True, added_after=2)
    somebody(store, FERN, ORDERS, unlisted=True, added_after=0)
    somebody(store, WREN, WREN, unlisted=True, added_after=2)  # nobody's name yet, and no company's
    before = set(listed(client))
    assert companies.move_stored(store, cfg) == 0 and set(listed(client)) == before


def test_what_i_owe_the_company_is_open_with_it_too(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    wrote(env)
    org = listed(client)[FERN]["id"]
    entry = next(p.id for p in store.read().list("person") if p.data.get("stands_for") == org)
    mine = {"owners": [{"person": pm_of(cfg)}], "promised_to": [entry], "status": "open"}
    add(store, "action", text="Send Fern House the measurements", **mine)
    assert listed(client)[FERN]["open_items"] == 2
    shown = page(store, "organization", org, pm=pm_of(cfg), cfg=cfg)
    assert len(shown["open_actions"]) == 2


# ---- what an earlier version kept ----


def test_a_company_kept_by_an_earlier_version_is_put_on_the_list_once(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [contact(ORDERS, FERN), contact(SALES, hints=(contact_tally.ROLE,))]
    one = somebody(store, FERN, ORDERS, unlisted=True, added_after=2)
    two = somebody(store, SALES, SALES, unlisted=True, added_after=2)
    waits = {"owners": [{"person": one}], "status": "open"}
    todo = add(store, "action", text=WANTED, **waits)
    assert companies.move_stored(store, cfg) == 2
    org = listed(client)[FERN]
    assert store.read().get("action", todo).data["owners"][0]["person"] == one
    assert org["addresses"] == [ORDERS, SALES] and org["open_items"] == 1
    assert {store.read().get("person", p).data["stands_for"] for p in (one, two)} == {org["id"]}
    at = store.read().ledger_position()
    assert companies.move_stored(store, cfg) == 0 and store.read().ledger_position() == at


# ---- off the list ----


def test_one_taken_off_the_list_stays_off_and_undo_brings_it_back(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [contact(ORDERS, FERN), contact(SALES, FERN)]
    dana = somebody(store, "Dana Lark", DANA)
    wrote(env)
    assert companies.settle(store, cfg) == 1
    org = listed(client)[FERN]
    assert org["people"] == 1 and org["can_go"]
    assert client.post(f"/api/organizations/{org['id']}/remove").status_code == 200
    assert FERN not in listed(client) and org_of(store, dana) == set()
    wrote(env, SALES, FERN, "Send the price of the blue paper", "Could you send the price of the blue paper by Friday?")
    assert companies.move_stored(store, cfg) == 0 and companies.settle(store, cfg) == 0
    assert FERN not in listed(client)
    assert client.post(f"/api/organizations/{org['id']}/restore").status_code == 200
    back = listed(client)[FERN]
    assert back["people"] == 1 and back["open_items"] == 2
    assert back["can_go"]  # the Undo says nothing about who works there, so it can be taken off again
    assert client.post(f"/api/organizations/{org['id']}/restore").status_code in (200, 409)  # pressed twice


def test_one_can_still_be_taken_off_after_the_app_kept_who_works_there_on_their_side(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    dana = somebody(
        store, "Dana Lark", DANA, sides=[cfg.workspace.project.personal or store.read().list("project")[0].id]
    )
    wrote(env)
    assert companies.settle(store, cfg) == 1
    person_memberships.move_stored(store)  # what each start of the app does
    assert store.read().get("person", dana).data["memberships"]
    org = listed(client)[FERN]
    assert org["can_go"]
    assert client.post(f"/api/organizations/{org['id']}/remove").status_code == 200
    assert FERN not in listed(client) and org_of(store, dana) == set()


def test_one_with_somebody_i_put_there_says_so_and_stays(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    dana = somebody(store, "Dana Lark", "dana@example.net")
    wrote(env)
    org = listed(client)[FERN]["id"]
    held = store.read().get("person", dana)
    step = {"op": "record.edit", "record": {"kind": "person", "id": dana}, "fields": {"org": org}}
    apply_as_person(store, cfg, [{**step, "read_version": held.version}], "Dana works there")
    assert not listed(client)[FERN]["can_go"]
    assert client.post(f"/api/organizations/{org}/remove").status_code == 409
    assert org_of(store, dana) == {org}


# ---- who writes for it ----


def test_whoever_writes_from_the_companys_own_site_is_put_under_it_once_with_undo(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    dana = somebody(store, "Dana Lark", DANA)
    marco = somebody(store, "Marco Orrin", "marco.orrin@gmail.com")
    wrote(env)
    assert companies.settle(store, cfg) == 1 and companies.settle(store, cfg) == 0
    org = listed(client)[FERN]
    assert org["people"] == 1 and org_of(store, dana) == {org["id"]} and org_of(store, marco) == set()
    change = next(c for c in store.read().list("changeset") if c.data.get("by_rule") == companies.RULE)
    undo(store, change.id)
    assert org_of(store, dana) == set() and companies.settle(store, cfg) == 0


def test_a_mail_service_anybody_can_have_says_nothing(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact("fernhouse@gmail.com", FERN, hints=(contact_tally.COMPANY,)))
    dana = somebody(store, "Dana Lark", "dana.lark@gmail.com")
    wrote(env, "fernhouse@gmail.com")
    assert FERN in listed(client) and companies.settle(store, cfg) == 0 and org_of(store, dana) == set()


def test_when_only_its_people_have_that_site_i_am_asked_once(screen):
    env, _, client = screen  # noqa: F811
    _, cfg, store = env
    org = add(store, "organization", name=FERN)
    somebody(store, "Osric Pell", "osric.pell@fernhouse.example", org=org)
    dana = somebody(store, "Dana Lark", DANA)
    assert companies.settle(store, cfg) == 1 and org_of(store, dana) == set()
    (line,) = asked(env)
    assert companies.settle(store, cfg) == 0  # asked already
    answer = {"changeset": line.changeset, "index": line.op}
    assert answer["changeset"], line
    said = client.post(f"/api/changesets/{line.changeset}/ops/{line.op}/decline")
    assert said.status_code == 200, said.text
    assert asked(env) == [] and companies.settle(store, cfg) == 0 and org_of(store, dana) == set()


def test_a_signature_that_names_the_company_puts_its_writer_there(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known += [contact(ORDERS, FERN), contact("dana.lark@gmail.com", "Dana Lark")]
    dana = somebody(store, "Dana Lark", "dana.lark@gmail.com")
    wrote(env)
    body = "Here is the sample you asked for.\n\n--\nDana Lark\nSales manager, Fern House\n"
    request = arrives(env, mail("Dana Lark <dana.lark@gmail.com>", ME, body), proved=True)
    outcomes = run(env, request, [])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert org_of(store, dana) == {listed(client)[FERN]["id"]}
    undo(store, made(store, request))
    assert org_of(store, dana) == set()


def test_a_company_only_named_in_the_text_is_no_signature(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known += [contact(ORDERS, FERN), contact("dana.lark@gmail.com", "Dana Lark")]
    dana = somebody(store, "Dana Lark", "dana.lark@gmail.com")
    wrote(env)
    body = "Did you ask\nFern House\nabout the paper?\n\n--\nDana Lark\n"
    run(env, arrives(env, mail("Dana Lark <dana.lark@gmail.com>", ME, body), proved=True), [])
    assert org_of(store, dana) == set() and listed(client)[FERN]["people"] == 0


def test_a_desk_where_i_work_myself_is_no_company_i_deal_with(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact("helpdesk@work.example", "Help Desk", hints=(contact_tally.ROLE,)))
    held = store.read().get("person", pm_of(cfg))
    somebody(store, "Maud Orrin", "maud.orrin@work.example", org=next(iter(org_of(store, held.id))))
    before = set(listed(client))
    wrote(env, "helpdesk@work.example", "Help Desk")
    assert set(listed(client)) == before and "Help Desk" in follow_ups(env)


def test_a_company_whose_site_one_of_another_companys_people_has_is_not_taken_for_it(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known.append(contact(ORDERS, FERN))
    other = add(store, "organization", name="Corner Paper")
    somebody(store, "Osric Pell", "osric.pell@fernhouse.example", org=other)
    wrote(env)
    assert listed(client)["Corner Paper"]["addresses"] == [] and listed(client)[FERN]["addresses"] == [ORDERS]


def says_they_work(env, person: str, body: str, company: str, quote: str) -> None:  # noqa: F811
    ops = [
        {
            "op": "record.set",
            "kind": "person",
            "id": person,
            "field": "org",
            "value": company,
            "evidence": {"quote": quote},
        }
    ]
    run(env, arrives(env, mail("Osric Pell <osric.pell@post.example>", ME, body)), ops)


def test_what_the_mail_says_puts_a_person_under_a_company_and_one_who_is_under_another_is_asked_about(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    osric = somebody(store, "Osric Pell", "osric.pell@post.example")
    body = "I started at Fern House this month, and I look after your order now."
    says_they_work(env, osric, body, FERN, "I started at Fern House this month")
    fern = listed(client)[FERN]
    assert org_of(store, osric) == {fern["id"]} and fern["people"] == 1
    other = "I also help out at Corner Paper."
    says_they_work(env, osric, other, "Corner Paper", "I also help out at Corner Paper")
    assert org_of(store, osric) == {fern["id"]} and "Corner Paper" not in listed(client)


def test_the_list_says_the_day_of_the_last_contact_as_the_page_of_whoever_was_in_touch_does(screen):
    """S-3210: the list looks at everybody at once, and says for each the day their own page says."""
    from engine import people_memory
    from engine.names import People

    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    wrote(env)
    (entry,) = (p for p in store.read().list("person") if p.data.get("stands_for"))
    for i, (sender, to, days) in enumerate(((ME, ORDERS, 9), (f"{FERN} <{ORDERS}>", ME, 4), (ME, WREN, 2))):
        sent = (NOW - timedelta(days=days)).isoformat()
        message = {"sender": sender, "participants": [to], "received": sent}
        seen = {"source": "inbox", "key": f"m{i}", "title": "Paper", "seen_at": sent, "content_hash": "c" * 64}
        add(store, "snapshot", **seen, message=message)
    store_people = People(store, cfg)
    everyone = {p.id for p in store.read().list("person")}
    at_once = people_memory.last_days(store.read(), cfg, store_people, everyone, NOW)
    for person in everyone:
        touch = people_memory.last_in_touch(store.read(), cfg, store_people, person, NOW)[0]
        assert at_once.get(person) == (touch.on if touch is not None else None), person
    assert at_once[entry.id] == (NOW - timedelta(days=4)).date()
    assert listed(client)[FERN]["last_contact"] == at_once[entry.id].isoformat()


def test_a_long_list_of_people_is_put_under_their_company_a_few_at_a_time(screen, monkeypatch):
    """S-3210: after an update many may be found at once; no look holds the other work up for all of them."""
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    wrote(env)
    monkeypatch.setattr(companies, "AT_ONCE", 2)
    for i, name in enumerate(("Osric Pell", "Riley Quinn", "Casey Older")):
        somebody(store, name, f"p{i}@fernhouse.example")
    assert [companies.settle(store, cfg) for _ in range(3)] == [2, 1, 0]
    assert listed(client)[FERN]["people"] == 3


# ---- two companies are never one because of what their addresses show ----

PRINTER, AIRLINE = "support@printer.example", "support@airline.example"
FALSE_FERN = "billing@fernh0use.example"


@pytest.mark.parametrize(
    ("shown", "first", "second"),
    [
        ("Support", "printer.example", "airline.example"),
        # Words the workspace's lists don't have: the sites still say they are two.
        ("Passenger Happiness", "Passenger Happiness", "Passenger Happiness (airline.example)"),
    ],
)
def test_two_companies_whose_desks_show_the_same_name_stay_two_and_nobody_is_put_under_the_other(
    screen, shown, first, second
):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    role = (contact_tally.ROLE, contact_tally.COMPANY)
    known += [contact(PRINTER, shown, hints=role), contact(AIRLINE, shown, hints=role)]
    ana = somebody(store, "Ana Lark", "ana@printer.example")
    gideon = somebody(store, "Gideon Lark", "gideon@airline.example")
    before = set(listed(client))
    wrote(env, PRINTER, shown)
    wrote(env, AIRLINE, shown, "Send the seat plan", "Could you send the seat plan by Friday?")
    rows = listed(client)
    assert set(rows) - before == {first, second}
    assert rows[first]["addresses"] == [PRINTER] and rows[second]["addresses"] == [AIRLINE]
    assert rows[first]["open_items"] == rows[second]["open_items"] == 1
    companies.settle(store, cfg)
    assert org_of(store, ana) == {rows[first]["id"]} and org_of(store, gideon) == {rows[second]["id"]}


def test_the_shipped_words_know_a_desk_from_a_company(env):  # noqa: F811
    cfg = SimpleNamespace(ui=SimpleNamespace(walkthrough=WalkthroughSettings()), language=env[1].language)
    for role in (
        "Support",
        "Customer Service",
        "Customer Support",
        "The Help Desk Team",
        "Sales & Billing",
        "Customer Care",
    ):
        assert companies.says_only_a_role(role, cfg), role
    for company in (FERN, "Harbor Bank", "Fern House Support", "Lantern Store"):
        assert not companies.says_only_a_role(company, cfg), company
    assert not companies.says_only_a_role("Mail Shop", cfg, "mailshop.example")


def test_a_look_alike_address_never_joins_the_company_i_have(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [contact(ORDERS, FERN), contact(FALSE_FERN, FERN)]
    mine = add(store, "organization", name=FERN)
    somebody(store, "Dana Lark", DANA, org=mine)
    other = somebody(store, "Osric Pell", "osric@fernh0use.example")
    wrote(env, FALSE_FERN)
    wrote(env, ORDERS, wanted="Send the price of the blue paper", body="Could you send the price of the blue paper?")
    rows = listed(client)
    assert rows[FERN]["id"] == mine and rows[FERN]["addresses"] == [ORDERS]
    assert rows[f"{FERN} (fernh0use.example)"]["addresses"] == [FALSE_FERN]
    companies.settle(store, cfg)
    assert org_of(store, other) == {rows[f"{FERN} (fernh0use.example)"]["id"]}


def test_an_address_anybody_can_have_never_joins_a_company_that_has_a_site(screen):
    env, known, client = screen  # noqa: F811
    known += [contact(ORDERS, FERN), contact("fernhouse.orders@gmail.com", FERN, hints=(contact_tally.ROLE,))]
    wrote(env)
    wrote(env, "fernhouse.orders@gmail.com", wanted="Send the invoice", body="Could you send the invoice?")
    assert listed(client)[FERN]["addresses"] == [ORDERS]


def test_a_sending_subdomain_of_a_company_is_still_the_company(screen):
    env, known, client = screen  # noqa: F811
    known += [contact(ORDERS, FERN), contact("help@mail.fernhouse.example", FERN, hints=(contact_tally.ROLE,))]
    wrote(env)
    wrote(env, "help@mail.fernhouse.example", wanted="Send the invoice", body="Could you send the invoice?")
    assert listed(client)[FERN]["addresses"] == [ORDERS, "help@mail.fernhouse.example"]


def test_a_company_whose_real_name_is_made_of_such_words_keeps_it(screen):
    env, known, client = screen  # noqa: F811
    known.append(contact("info@mailshop.example", "Mail Shop", hints=(contact_tally.ROLE,)))
    wrote(env, "info@mailshop.example", "Mail Shop")
    assert listed(client)["Mail Shop"]["addresses"] == ["info@mailshop.example"]


def test_a_job_in_a_signature_puts_nobody_under_a_company_called_by_that_job(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known.append(contact("dana.lark@gmail.com", "Dana Lark"))
    dana = somebody(store, "Dana Lark", "dana.lark@gmail.com")
    add(store, "organization", name="Support Team")
    body = "See you on Sunday.\n\n--\nDana Lark\nSupport Team, Corner Hotels\n"
    run(env, arrives(env, mail("Dana Lark <dana.lark@gmail.com>", ME, body), proved=True), [])
    assert org_of(store, dana) == set()


def test_same_named_desks_an_earlier_version_kept_become_two_companies(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    role = (contact_tally.ROLE, contact_tally.COMPANY)
    known += [contact(PRINTER, "Support", hints=role), contact(AIRLINE, "Support", hints=role)]
    for address in (PRINTER, AIRLINE):
        somebody(store, "Support", address, unlisted=True, added_after=1)
    assert companies.move_stored(store, cfg) == 2
    rows = listed(client)
    assert rows["printer.example"]["addresses"] == [PRINTER] and rows["airline.example"]["addresses"] == [AIRLINE]


# ---- one company on two sides ----


@pytest.fixture
def two_sides(post):  # noqa: F811
    """A person with two sides who writes to the same company from both."""
    (ws, cfg, store), known = post
    sides.set_business(ws, store, cfg, "Second Desk", kind="business")
    cfg = ws.config(env={})
    first, second = sides.side_ids(store.read(), cfg)
    app = create_app(ws, cfg, TOKEN, start_worker=False)
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    box = ws, cfg, store
    known += [
        contact(ORDERS, FERN, hints=(contact_tally.COMPANY,)),
        contact(SALES, FERN, hints=(contact_tally.COMPANY,)),
    ]
    return box, known, client, first, second


def wrote_on(env, side: str, address: str, wanted: str, body: str = WORDS) -> None:  # noqa: F811
    request = arrives(env, mail(ME, f"{FERN} <{address}>", body), by_you=True)
    outcomes = run(env, request, [ask(address, quote=body, text=wanted, project=side)])
    assert statuses(outcomes) == ["applied"], why(outcomes)


def page_of(store, cfg, org: str) -> list[str]:
    shown = page(store, "organization", org, pm=pm_of(cfg), today=NOW.date(), cfg=cfg)
    return [a["text"] for a in shown["open_actions"]]


@pytest.mark.parametrize("site", [True, False], ids=["with a name", "with its site only"])
def test_a_company_on_two_sides_is_one_on_each_and_neither_shows_the_others_address_or_to_do(two_sides, site):
    """S-3263"""
    env, known, client, first, second = two_sides  # noqa: F811
    _, cfg, store = env
    shown = FERN if site else "fernhouse.example"
    if not site:
        known[:] = [contact(a, "", hints=(contact_tally.COMPANY, contact_tally.ROLE)) for a in (ORDERS, SALES)]
    before = {o["id"] for o in client.get("/api/organizations").json()}
    body = {True: f"{FERN} <%s>", False: "%s"}[site]
    for side, address, wanted in ((first, ORDERS, "Send the paper"), (second, SALES, "Mend my own chair")):
        request = arrives(env, mail(ME, body % address, WORDS), by_you=True)
        outcomes = run(env, request, [ask(address, quote=WORDS, text=wanted, project=side)])
        assert statuses(outcomes) == ["applied"], why(outcomes)
    rows = [o for o in client.get("/api/organizations").json() if o["id"] not in before]
    assert {(o["name"], *o["addresses"], o["open_items"]) for o in rows} == {
        (shown, ORDERS, 1),
        (shown, SALES, 1),
    }
    by = {o["addresses"][0]: o["id"] for o in rows}
    assert page_of(store, cfg, by[ORDERS]) == ["Send the paper"]
    assert page_of(store, cfg, by[SALES]) == ["Mend my own chair"]
    assert organizations.sides_of(store.read(), cfg, store.read().get("organization", by[ORDERS])) == {first}
    assert organizations.sides_of(store.read(), cfg, store.read().get("organization", by[SALES])) == {second}


def test_one_address_written_to_on_two_sides_shows_on_the_companys_page_only_what_is_on_its_side(two_sides):
    """S-3263"""
    env, _, client, first, second = two_sides  # noqa: F811
    _, cfg, store = env
    wrote_on(env, first, ORDERS, "Send the paper")
    wrote_on(env, second, ORDERS, "Mend my own chair", "Could you mend my own chair, please?")
    row = listed(client)[FERN]
    assert row["open_items"] == 1 and page_of(store, cfg, row["id"]) == ["Send the paper"]


def test_two_entries_of_one_company_are_told_apart_by_their_side_in_the_list_and_when_i_pick(two_sides):
    """S-3274"""
    from engine import same_name
    from engine.names import People

    env, _, client, first, second = two_sides  # noqa: F811
    _, cfg, store = env
    wrote_on(env, first, ORDERS, "Send the paper")
    wrote_on(env, second, SALES, "Mend my own chair", "Could you mend my own chair, please?")
    names = sides.side_names(store.read(), cfg)
    rows = {o["addresses"][0]: o["apart"] for o in client.get("/api/organizations").json() if o["name"] == FERN}
    assert rows == {ORDERS: names[first], SALES: names[second]}
    entries = [p.id for p in store.read().list("person") if p.data["full_name"] == FERN]
    offered = same_name.option_names(store.read(), cfg, People(store, cfg), entries)
    assert {name for _, name in offered} == {f"{FERN} ({names[side]})" for side in (first, second)}


def test_a_second_desk_on_the_same_side_still_joins_the_company(two_sides):
    """S-3263"""
    env, _, client, first, _ = two_sides  # noqa: F811
    wrote_on(env, first, ORDERS, "Send the paper")
    wrote_on(env, first, SALES, "Send the price list", "Could you send the price list?")
    row = listed(client)[FERN]
    assert row["addresses"] == [ORDERS, SALES] and row["open_items"] == 2


# ---- what came from mail is as safe to undo as anything else ----


def test_undo_of_the_to_do_that_made_a_company_works_after_somebody_was_put_under_it(screen):
    """S-3264: whoever the assistant put there is under nothing again, and the company goes with its to-do."""
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    dana = somebody(
        store, "Dana Lark", DANA, sides=[cfg.workspace.project.personal or store.read().list("project")[0].id]
    )
    before = set(listed(client))
    request = wrote(env)
    assert companies.settle(store, cfg) == 1 and org_of(store, dana)
    person_memberships.move_stored(store)  # what each start of the app does: where they work is kept on their side
    answer = client.post(f"/api/changesets/{made(store, request)}/undo", json={}).json()
    assert answer["restored"] and not answer["skipped"] and not answer["left"]
    assert set(listed(client)) == before and org_of(store, dana) == set()
    assert store.read().get("person", dana).data["full_name"] == "Dana Lark"
    assert not any(a.data["text"] == WANTED for a in store.read().list("action"))


def i_put_somebody_there(env, org: str) -> None:  # noqa: F811
    _, cfg, store = env
    osric = store.read().get("person", somebody(store, "Osric Pell", "osric.pell@post.example"))
    step = {"op": "record.edit", "record": {"kind": "person", "id": osric.id}, "fields": {"org": org}}
    apply_as_person(store, cfg, [{**step, "read_version": osric.version}], "Osric works there")


def i_named_it(env, org: str) -> None:  # noqa: F811
    _, cfg, store = env
    step = {"op": "record.edit", "record": {"kind": "organization", "id": org}, "fields": {"notes": "Paper by post"}}
    version = store.read().get("organization", org).version
    apply_as_person(store, cfg, [{**step, "read_version": version}], "What it is")


def i_asked_it_for_more(env, org: str) -> None:  # noqa: F811
    wrote(env, wanted="Send the price of the blue paper", body="Could you send the price of the blue paper by Friday?")


@pytest.mark.parametrize("since", [i_put_somebody_there, i_named_it, i_asked_it_for_more])
def test_a_company_i_used_since_stays_when_its_first_to_do_is_undone_and_the_answer_says_so(screen, since):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known.append(contact(ORDERS, FERN))
    dana = somebody(store, "Dana Lark", DANA)
    request = wrote(env)
    companies.settle(store, cfg)
    org = listed(client)[FERN]["id"]
    since(env, org)
    answer = client.post(f"/api/changesets/{made(store, request)}/undo", json={}).json()
    assert answer["restored"] and not answer["skipped"]
    assert answer["left"] == [{"kind": "organization", "id": org, "field": "name"}]
    assert not any(a.data["text"] == WANTED for a in store.read().list("action"))
    assert listed(client)[FERN]["id"] == org and org_of(store, dana) == {org}


def test_the_list_gives_the_address_of_each_company_found_in_mail_and_none_for_one_i_added(screen):
    """S-3264: the address is what says on the list that a company was found in mail."""
    env, known, client = screen  # noqa: F811
    known.append(contact(ORDERS, FERN))
    add(env[2], "organization", name="Corner Paper")
    wrote(env)
    rows = listed(client)
    assert rows[FERN]["addresses"] == [ORDERS] and rows["Corner Paper"]["addresses"] == []


# ---- mail that isn't really from there ----


def test_a_message_marked_as_forged_puts_nobody_under_the_company_it_names(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known += [contact(ORDERS, FERN), contact("dana.lark@gmail.com", "Dana Lark")]
    dana = somebody(store, "Dana Lark", "dana.lark@gmail.com")
    wrote(env)
    body = "I work at Fern House now.\n\n--\nDana Lark\nSales manager, Fern House\n"
    text = mail("Dana Lark <dana.lark@gmail.com>", ME, body)
    assert run(env, arrives(env, text, proved=False), []) == [] and org_of(store, dana) == set()
    said = {"quote": "I work at Fern House now"}
    step = {"op": "record.set", "kind": "person", "id": dana, "field": "org", "value": FERN, "evidence": said}
    (held,) = run(env, arrives(env, mail("Dana Lark <dana.lark@gmail.com>", ME, body + " "), proved=False), [step])
    assert held["status"] == "held" and org_of(store, dana) == set()


def test_somebody_first_kept_from_a_message_marked_as_forged_works_nowhere(screen):
    env, known, client = screen  # noqa: F811
    _, _, store = env
    known += [contact(ORDERS, FERN), contact("wren.harrow@post.example", "Wren Harrow")]
    wrote(env)
    body = "I work at Fern House now, and I look after your order."
    step = {"op": "person.add", "full_name": "Wren Harrow", "org": FERN}
    text = mail("Wren Harrow <wren.harrow@post.example>", ME, body)
    run(env, arrives(env, text, proved=False), [step])
    assert listed(client)[FERN]["people"] == 0


# ---- a person behind a role address ----

STUDIO = "info@orrinpottery.example"
MAUD = "Maud Orrin"
ROLE = (contact_tally.ROLE,)


@pytest.mark.parametrize(
    "body, wanted",
    [
        ("Hi Maud,\n\nCould you send the blue bowl by Friday?", "Could you send the blue bowl by Friday?"),
        ("Dear Maud, could you send the blue bowl by Friday?", "could you send the blue bowl by Friday?"),
    ],
)
def test_a_person_i_write_to_at_a_role_address_is_a_person_and_no_company(screen, body, wanted):
    env, known, client = screen  # noqa: F811
    known.append(contact(STUDIO, MAUD, hints=ROLE))
    before = set(listed(client))
    request = arrives(env, mail(ME, f"{MAUD} <{STUDIO}>", body), by_you=True)
    outcomes = run(env, request, [ask(STUDIO, quote=wanted, text="Send the blue bowl")])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert set(listed(client)) == before
    (entry,) = [p for p in client.get("/api/people").json() if STUDIO in str(p["how_to_reach"])]
    assert entry["name"] == MAUD and not entry["unlisted"] and not entry["stands_for"]


@pytest.mark.parametrize("signed", ["Maud", "Maud Orrin\nOrrin Pottery", "Best wishes,\nMaud x"])
def test_a_person_who_writes_from_a_role_address_is_a_person_and_no_company(screen, signed):
    env, known, client = screen  # noqa: F811
    _, cfg, _ = env
    known.append(contact(STUDIO, MAUD, hints=ROLE))
    before = set(listed(client))
    promise = "I'll send you the blue bowl by Friday."
    request = arrives(env, mail(f"{MAUD} <{STUDIO}>", ME, f"{promise}\n\n{signed}\n"), proved=True)
    outcomes = run(env, request, [owed(cfg, MAUD, quote=promise, text="Send the blue bowl")])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert set(listed(client)) == before
    (entry,) = [p for p in client.get("/api/people").json() if STUDIO in str(p["how_to_reach"])]
    assert entry["name"] == MAUD and not entry["unlisted"]


@pytest.mark.parametrize(
    "shown, signed", [("Blue Heron", "Blue Heron"), ("Blue Heron", "Blue Heron Crafts"), ("Blue Heron", "The team")]
)
def test_a_company_that_writes_from_its_role_address_is_still_a_company(screen, shown, signed):
    env, known, client = screen  # noqa: F811
    _, cfg, _ = env
    address = "info@blueheroncrafts.example"
    known.append(contact(address, shown, hints=ROLE))
    promise = "We'll send you the blue bowl by Friday."
    request = arrives(env, mail(f"{shown} <{address}>", ME, f"Hi,\n\n{promise}\n\n{signed}\n"), proved=True)
    outcomes = run(env, request, [owed(cfg, shown, quote=promise, text="Send the blue bowl")])
    assert statuses(outcomes) == ["applied"], why(outcomes)
    assert listed(client)[shown]["addresses"] == [address]


def test_a_person_an_earlier_version_kept_at_a_role_address_does_not_become_a_company(screen):
    env, known, client = screen  # noqa: F811
    _, cfg, store = env
    known += [contact(STUDIO, MAUD, hints=ROLE), contact(SALES, "Fern House Orders", hints=ROLE)]
    source = arrives(env, mail(f"{MAUD} <{STUDIO}>", ME, "I'll send you the blue bowl by Friday.\n\nMaud\n"))
    maud = somebody(store, MAUD, STUDIO, unlisted=True, added_after=1)
    somebody(store, "Fern House Orders", SALES, unlisted=True, added_after=1)
    made_from = store.read().get("request", source).data["source"]
    add(store, "action", text="Send the blue bowl", owners=[{"person": maud}], status="open", source=made_from)
    assert companies.move_stored(store, cfg) == 1
    assert "Fern House Orders" in listed(client) and MAUD not in listed(client)
