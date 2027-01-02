"""The arithmetic of splitting. Nothing here uses the database."""

from collections.abc import Mapping
from uuid import UUID


def by_parts(total: int, parts: Mapping[UUID, int], expense_id: UUID) -> dict[UUID, int]:
    """Divides an amount in proportion, such as 2:1:1. Equal parts give an equal split.

    Paise can't be cut, so ₹100 for three is ₹33.34, ₹33.33 and ₹33.33. Those most short
    after rounding down get a paisa first. When they are level, the order depends on the
    expense, so the same person doesn't always pay extra, but editing it changes nothing.
    """
    everything = sum(parts.values())
    shares = {person: total * part // everything for person, part in parts.items()}

    def most_short_first(person: UUID) -> tuple[int, int]:
        return -(total * parts[person] % everything), person.int ^ expense_id.int

    left_over = total - sum(shares.values())
    for person in sorted(parts, key=most_short_first)[:left_over]:
        shares[person] += 1
    return shares


def rupees(paise: int) -> str:
    """12345678 is ₹1,23,456.78 and 5000 is ₹50."""
    whole, rest = divmod(abs(paise), 100)
    digits = str(whole)
    groups = [digits[-3:]]
    digits = digits[:-3]
    while digits:
        groups.insert(0, digits[-2:])
        digits = digits[:-2]
    return ("-" if paise < 0 else "") + "₹" + ",".join(groups) + (f".{rest:02}" if rest else "")
