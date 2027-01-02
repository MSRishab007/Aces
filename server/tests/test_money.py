"""Expenses and balances. Amounts are in paise, so 120000 is ₹1,200."""

from collections import Counter
from datetime import date, timedelta
import random
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.money.models import Balance, BalanceEntry
from app.money.split import by_parts, rupees
from tests.test_chat import changes, in_list, load, send


@pytest.fixture
def priya(person, rahul, group):
    priya = person("Priya")
    code = rahul.call("POST", group + "/invites").json()["code"]
    priya.call("POST", f"/invites/{code}/join")
    return priya


def expense(paid, among, split="equal", note="Dinner", **more):
    """expense({rahul: 120000}, [rahul, aman]), or among={rahul: 2, aman: 1} for other splits."""
    key = {"exact": "amount", "shares": "parts"}.get(split)
    return {
        "note": note,
        "total": sum(paid.values()),
        "spent_on": "2026-12-31",
        "paid_by": [{"user_id": p.id, "amount": amount} for p, amount in paid.items()],
        "split": split,
        "split_among": [
            {"user_id": p.id, **({key: among[p]} if key else {})} for p in among
        ],
        **more,
    }


def add(someone, group, *args, **more):
    body = {"client_id": str(uuid4()), **expense(*args, **more)}
    reply = someone.call("POST", group + "/expenses", **body)
    assert reply.status_code == 201, reply.text
    return reply.json()


def edit(someone, old, *args, version=None, **more):
    version = version or old["version"]
    return someone.call("PUT", f"/expenses/{old['id']}", version=version, **expense(*args, **more))


def balances(someone, group):
    return {b["name"]: b["amount"] for b in someone.call("GET", group + "/balances").json()}


def shares(shown):
    return {one["name"]: one["amount"] for one in shown["split_among"]}


def cards(someone, group):
    return [m for m in load(someone, group)["messages"] if m["kind"] == "expense"]


# ---------- the arithmetic ----------


def test_rupees():
    amounts = [0, 5, 100, 12345, 120000, 12345678, 1234567890, -5050]
    assert [rupees(a) for a in amounts] == [
        "₹0", "₹0.05", "₹1", "₹123.45", "₹1,200", "₹1,23,456.78", "₹1,23,45,678.90", "-₹50.50",
    ]  # fmt: skip


def test_splits_always_add_up_and_are_fair():
    chance = random.Random(1)
    for _ in range(2000):
        parts = {UUID(int=chance.getrandbits(128)): chance.randint(1, 9) for _ in range(chance.randint(1, 12))}
        total = chance.randint(1, 10**6)
        found = by_parts(total, parts, UUID(int=chance.getrandbits(128)))
        assert sum(found.values()) == total
        for person, part in parts.items():
            assert abs(found[person] - total * part / sum(parts.values())) < 1


def test_the_extra_paisa_is_not_always_the_same_persons():
    people = {uuid4(): 1 for _ in range(3)}
    lucky = Counter()
    for _ in range(300):
        found = by_parts(10000, people, uuid4())
        assert sorted(found.values()) == [3333, 3333, 3334]
        lucky[max(found, key=found.get)] += 1
    assert min(lucky.values()) > 50


# ---------- adding ----------


def test_equal_split(rahul, aman, priya, group):
    added = add(rahul, group, {rahul: 120000}, [rahul, aman, priya])
    assert shares(added) == {"Rahul": 40000, "Aman": 40000, "Priya": 40000}
    assert (added["version"], added["action"], added["created_by"]["name"]) == (1, "added", "Rahul")
    assert balances(aman, group) == {"Rahul": 80000, "Aman": -40000, "Priya": -40000}


def test_exact_split_and_several_payers(rahul, aman, priya, group):
    add(rahul, group, {rahul: 70000, aman: 30000}, {aman: 25000, priya: 75000}, split="exact")
    assert balances(rahul, group) == {"Rahul": 70000, "Aman": 5000, "Priya": -75000}


def test_split_by_shares(rahul, aman, priya, group):
    added = add(aman, group, {aman: 100001}, {rahul: 2, aman: 1, priya: 1}, split="shares")
    assert sum(shares(added).values()) == 100001
    assert shares(added)["Rahul"] in (50000, 50001)
    assert {o["name"]: o["parts"] for o in added["split_among"]} == {"Rahul": 2, "Aman": 1, "Priya": 1}


def test_an_expense_only_for_yourself_changes_no_balance(rahul, group, db):
    add(rahul, group, {rahul: 5000}, [rahul])
    assert balances(rahul, group) == {"Rahul": 0, "Aman": 0}
    assert db.scalar(select(func.count()).select_from(BalanceEntry)) == 0


def test_sending_again_adds_it_only_once(rahul, aman, group):
    client_id = str(uuid4())
    first = add(rahul, group, {rahul: 1000}, [rahul, aman], client_id=client_id)
    again = add(rahul, group, {rahul: 1000}, [rahul, aman], client_id=client_id)
    assert first == again
    assert balances(rahul, group) == {"Rahul": 500, "Aman": -500}
    assert len(cards(rahul, group)) == 1


@pytest.mark.parametrize(
    "wrong",
    [
        {"total": 999},
        {"total": 0, "paid_by": []},
        {"total": 1000.5},
        {"total": "1000"},
        {"total": 10**10},
        {"note": "  "},
        {"note": "x" * 101},
        {"split": "exact"},
        {"split": "shares"},
        {"split": "random"},
        {"split_among": []},
        {"currency": "USD"},
        {"spent_on": "1999-12-31"},
        {"spent_on": str(date.today() + timedelta(days=3))},
        {"tags": ["Goa Trip"]},
        {"tags": ["#Goa"]},
        {"tags": [f"t{i}" for i in range(11)]},
    ],
)
def test_wrong_details_are_refused(rahul, aman, group, wrong):
    body = {"client_id": str(uuid4()), **expense({rahul: 1000}, [rahul, aman]), **wrong}
    assert rahul.call("POST", group + "/expenses", **body).status_code == 422
    assert cards(rahul, group) == []


def test_shares_that_do_not_add_up_are_refused(rahul, aman, group):
    body = expense({rahul: 1000}, {rahul: 500, aman: 499}, split="exact", client_id=str(uuid4()))
    assert rahul.call("POST", group + "/expenses", **body).status_code == 422
    body = expense({rahul: 1000}, [rahul, rahul], client_id=str(uuid4()))
    assert rahul.call("POST", group + "/expenses", **body).status_code == 422


# ---------- editing ----------


def test_edit_changes_balances_by_the_difference(rahul, aman, priya, group):
    """The example in our design document."""
    old = add(rahul, group, {rahul: 120000}, [rahul, aman, priya])
    new = edit(aman, old, {rahul: 180000}, [rahul, aman, priya]).json()
    assert (new["version"], new["action"], new["changed_by"]["name"]) == (2, "edited", "Aman")
    assert balances(rahul, group) == {"Rahul": 120000, "Aman": -60000, "Priya": -60000}
    lines = rahul.call("GET", f"{group}/balances/{aman.id}").json()
    assert lines["balance"] == -60000
    assert [(e["amount"], e["action"]) for e in lines["entries"]] == [
        (-20000, "edited"),
        (-40000, "added"),
    ]


def test_edit_can_change_who_paid_and_who_shares(rahul, aman, priya, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    edit(rahul, old, {priya: 1000}, [aman, priya])
    assert balances(rahul, group) == {"Rahul": 0, "Aman": -500, "Priya": 500}


def test_two_people_editing_at_once(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    assert edit(rahul, old, {rahul: 2000}, [rahul, aman]).status_code == 200
    late = edit(aman, old, {rahul: 3000}, [rahul, aman])
    assert late.status_code == 409
    # The same edit sent again is fine, because the expense already says that.
    assert edit(rahul, old, {rahul: 2000}, [rahul, aman]).json()["version"] == 2
    assert balances(rahul, group) == {"Rahul": 1000, "Aman": -1000}


def test_history(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman], tags=["Goa"])
    edit(aman, old, {rahul: 2000}, [rahul, aman], note="Lunch")
    rahul.call("DELETE", f"/expenses/{old['id']}")
    rahul.call("POST", f"/expenses/{old['id']}/restore")
    shown = aman.call("GET", f"/expenses/{old['id']}").json()
    assert [(v["action"], v["note"], v["total"], v["changed_by"]["name"]) for v in shown["history"]] == [
        ("added", "Dinner", 1000, "Rahul"),
        ("edited", "Lunch", 2000, "Aman"),
        ("deleted", "Lunch", 2000, "Rahul"),
        ("restored", "Lunch", 2000, "Rahul"),
    ]
    assert shown["history"][0]["tags"] == ["Goa"]


def test_delete_and_restore(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    address = f"/expenses/{old['id']}"
    for _ in range(2):
        assert aman.call("DELETE", address).json()["deleted_at"]
        assert balances(rahul, group) == {"Rahul": 0, "Aman": 0}
    assert edit(rahul, old, {rahul: 1}, [aman], version=2).status_code == 409
    assert rahul.call("GET", group + "/expenses").json()["expenses"] == []
    [gone] = rahul.call("GET", group + "/expenses?deleted=true").json()["expenses"]
    assert gone["id"] == old["id"]
    for _ in range(2):
        assert rahul.call("POST", address + "/restore").json()["deleted_at"] is None
        assert balances(rahul, group) == {"Rahul": 500, "Aman": -500}


def test_balances_after_hundreds_of_random_changes(rahul, aman, priya, group, db):
    """Compares the saved balances with ones worked out from nothing."""
    chance, people, live = random.Random(7), [rahul, aman, priya], {}

    def random_expense():
        payers = chance.sample(people, chance.randint(1, 3))
        paid = {p: chance.randint(1, 50000) for p in payers}
        among = {p: chance.randint(1, 5) for p in chance.sample(people, chance.randint(1, 3))}
        return paid, among

    for _ in range(150):
        who, pick = chance.choice(people), chance.random()
        if pick < 0.4 or not live:
            new = add(who, group, *random_expense(), split="shares")
        else:
            old = live[chance.choice(list(live))]
            if old["deleted_at"]:
                new = who.call("POST", f"/expenses/{old['id']}/restore").json()
            elif pick < 0.6:
                new = who.call("DELETE", f"/expenses/{old['id']}").json()
            else:
                new = edit(who, old, *random_expense(), split="shares").json()
        live[new["id"]] = new

    expected = Counter({p.name: 0 for p in people})
    for one in live.values():
        if not one["deleted_at"]:
            for payer in one["paid_by"]:
                expected[payer["name"]] += payer["amount"]
            for name, amount in shares(one).items():
                expected[name] -= amount
    assert balances(rahul, group) == expected
    assert sum(expected.values()) == 0
    entries = select(BalanceEntry.user_id, func.sum(BalanceEntry.amount)).group_by(BalanceEntry.user_id)
    saved = select(Balance.user_id, Balance.amount)
    assert {u: int(a) for u, a in db.execute(entries)} == dict(db.execute(saved).all())


# ---------- the chat ----------


def test_cards(rahul, aman, group):
    old = add(rahul, group, {rahul: 120000}, [rahul, aman], tags=["GoaTrip"])
    [card] = cards(aman, group)
    assert card["sentence"] == "Rahul added Dinner: ₹1,200"
    assert (card["linked_id"], card["tags"], card["sender_id"]) == (old["id"], ["GoaTrip"], rahul.id)
    assert card["data"]["paid"] == {rahul.id: 120000}
    assert card["data"]["shares"] == {rahul.id: 60000, aman.id: 60000}

    seen = load(aman, group)["change_number"]
    edit(aman, old, {rahul: 160000}, [rahul, aman], tags=["goatrip"])
    missed = changes(rahul, group, seen)["messages"]
    assert {m["data"]["current"] for m in missed} == {True, False}
    first, second = cards(rahul, group)
    assert (first["data"]["current"], first["tags"]) == (False, [])
    assert (second["data"]["current"], second["tags"]) == (True, ["GoaTrip"])
    assert second["sentence"] == "Aman changed Dinner from ₹1,200 to ₹1,600"
    assert second["data"]["before"]["total"] == 120000

    rahul.call("DELETE", f"/expenses/{old['id']}")
    assert cards(rahul, group)[-1]["sentence"] == "Rahul deleted Dinner (₹1,600)"
    rahul.call("POST", f"/expenses/{old['id']}/restore")
    assert cards(rahul, group)[-1]["sentence"] == "Rahul restored Dinner: ₹1,600"
    assert [c["data"]["current"] for c in cards(rahul, group)] == [False, False, False, True]


def test_changing_only_the_note_or_tags_updates_the_same_card(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    edit(aman, old, {rahul: 1000}, [rahul, aman], note="Lunch", tags=["Food"], spent_on="2026-12-30")
    [card] = cards(rahul, group)
    assert (card["sentence"], card["tags"]) == ("Rahul added Lunch: ₹10", ["Food"])
    assert (card["data"]["edited"], card["data"]["spent_on"]) == (True, "2026-12-30")


def test_changing_only_who_pays_says_so(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    edit(rahul, old, {rahul: 1000}, [aman])
    assert cards(rahul, group)[-1]["sentence"] == "Rahul changed who pays for Dinner (₹10)"


def test_only_people_whose_balance_changes_are_alerted(rahul, aman, priya, group):
    add(rahul, group, {rahul: 1000}, [rahul, aman])
    alerts = [in_list(p)["unread_mentions"] for p in (rahul, aman, priya)]
    assert alerts == [0, 1, 0]
    assert in_list(priya)["unread"] == 1


def test_a_card_can_be_answered_but_not_edited_or_deleted_as_a_message(rahul, aman, group):
    add(rahul, group, {rahul: 1000}, [rahul, aman])
    [card] = cards(rahul, group)
    assert send(aman, group, "Ok", reply_to_id=card["id"])["reply_to"]["sentence"] == "Rahul added Dinner: ₹10"
    assert rahul.call("DELETE", f"/messages/{card['id']}").status_code == 403
    assert rahul.call("PATCH", f"/messages/{card['id']}", text="x").status_code == 403


# ---------- lists ----------


def test_expenses_are_listed_by_the_day_of_spending(rahul, aman, group):
    days = ["2026-12-20", "2026-12-25", "2026-12-25", "2026-12-22"]
    ids = [add(rahul, group, {rahul: 100}, [aman], spent_on=day)["id"] for day in days]
    order = [ids[2], ids[1], ids[3], ids[0]]
    page = rahul.call("GET", group + "/expenses?limit=2").json()
    assert ([e["id"] for e in page["expenses"]], page["has_more"]) == (order[:2], True)
    page = rahul.call("GET", f"{group}/expenses?limit=2&before={order[1]}").json()
    assert ([e["id"] for e in page["expenses"]], page["has_more"]) == (order[2:], False)
    assert rahul.call("GET", f"{group}/expenses?before={uuid4()}").status_code == 404


def test_entries_arrive_in_parts(rahul, aman, group):
    for _ in range(3):
        add(rahul, group, {rahul: 100}, [aman])
    page = rahul.call("GET", f"{group}/balances/{aman.id}?limit=2").json()
    assert (len(page["entries"]), page["has_more"], page["balance"]) == (2, True, -300)
    last = page["entries"][-1]["id"]
    page = rahul.call("GET", f"{group}/balances/{aman.id}?limit=2&before={last}").json()
    assert (len(page["entries"]), page["has_more"]) == (1, False)


# ---------- people who leave, and who may do this ----------


def test_people_who_left(rahul, aman, priya, group):
    old = add(rahul, group, {rahul: 900}, [rahul, aman, priya])
    aman.call("POST", group + "/leave")
    assert balances(rahul, group) == {"Rahul": 600, "Aman": -300, "Priya": -300}
    left = {b["name"]: b["in_group"] for b in rahul.call("GET", group + "/balances").json()}
    assert left == {"Rahul": True, "Aman": False, "Priya": True}
    # The old expense can still be corrected, but Aman can't be in a new one.
    assert edit(rahul, old, {rahul: 1200}, [rahul, aman, priya]).status_code == 200
    body = expense({rahul: 100}, [aman], client_id=str(uuid4()))
    assert rahul.call("POST", group + "/expenses", **body).status_code == 409
    edit(rahul, old, {rahul: 1200}, [rahul, priya], version=2)
    assert "Aman" not in balances(rahul, group)  # settled, so no longer listed
    assert edit(rahul, old, {rahul: 1200}, [rahul, aman], version=3).status_code == 409


def test_strangers(rahul, aman, group, person):
    mallory = person("Mallory")
    old = add(rahul, group, {rahul: 100}, [aman])
    body = expense({rahul: 100}, [mallory], client_id=str(uuid4()))
    assert rahul.call("POST", group + "/expenses", **body).status_code == 409
    address, body = f"/expenses/{old['id']}", expense({rahul: 1}, [rahul], client_id=str(uuid4()))
    for method, where, details in [
        ("GET", group + "/expenses", {}),
        ("POST", group + "/expenses", body),
        ("GET", group + "/balances", {}),
        ("GET", f"{group}/balances/{rahul.id}", {}),
        ("GET", address, {}),
        ("PUT", address, {**body, "version": 1}),
        ("DELETE", address, {}),
        ("POST", address + "/restore", {}),
    ]:
        assert mallory.call(method, where, **details).status_code == 404, (method, where)
    missing = mallory.call("GET", f"/expenses/{uuid4()}")
    assert missing.json() == mallory.call("GET", address).json()
    assert rahul.call("GET", f"{group}/balances/{mallory.id}").status_code == 404


def test_money_can_be_switched_off_without_losing_anything(rahul, aman, group):
    old = add(rahul, group, {rahul: 1000}, [rahul, aman])
    rahul.call("PUT", group + "/modules/money", on=False)
    for method, where in [
        ("GET", group + "/balances"),
        ("GET", group + "/expenses"),
        ("GET", f"/expenses/{old['id']}"),
        ("DELETE", f"/expenses/{old['id']}"),
    ]:
        assert rahul.call(method, where).status_code == 403
    rahul.call("PUT", group + "/modules/money", on=True)
    assert balances(rahul, group) == {"Rahul": 500, "Aman": -500}
