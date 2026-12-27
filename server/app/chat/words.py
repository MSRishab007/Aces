"""Finds the mentions, tags and emoji in what people write.

A mention is stored as the person's ID, so it still works when someone changes their name:

    <@6f1c0b52-…>   shown as @Rahul
    <@everyone>     shown as @everyone

The app writes these when someone picks a person from its list.
"""

from collections.abc import Callable
import re
import unicodedata
from uuid import UUID

import emoji

EVERYONE = "everyone"
_MENTION = re.compile(r"<@(everyone|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})>")

MOST_TAGS = 10
LONGEST_TAG = 30


# ---------- mentions ----------


def mentions_in(text: str) -> tuple[set[UUID], bool]:
    """The people mentioned, and whether everyone is."""
    found = set(_MENTION.findall(text))
    return {UUID(one) for one in found - {EVERYONE}}, EVERYONE in found


def without_ids(text: str, name: Callable[[str], str]) -> str:
    """Changes <@6f1c…> to @Rahul."""
    return _MENTION.sub(lambda m: "@" + (EVERYONE if m[1] == EVERYONE else name(m[1])), text)


# ---------- tags ----------


def tag_key(name: str) -> str:
    """The same for #GoaTrip and #goatrip, so they are one tag."""
    return unicodedata.normalize("NFC", name).casefold()


def tags_in(text: str) -> list[str]:
    """The tags in a text, without the # and without repeats.

    A tag follows a space, so web addresses such as example.com/#top are left alone.
    It needs a letter, so "we are #1" is not a tag.
    """
    found: dict[str, str] = {}
    for start, letter in enumerate(text):
        if letter != "#" or (start > 0 and not (text[start - 1].isspace() or text[start - 1] in "(,")):
            continue
        end = start + 1
        while end < len(text) and _in_tag(text[end]):
            end += 1
        name = unicodedata.normalize("NFC", text[start + 1 : end])
        if any(letter.isalpha() for letter in name):
            found.setdefault(tag_key(name), name)
    return list(found.values())


def check_tags(names: list[str]) -> list[str]:
    if len(names) > MOST_TAGS:
        raise ValueError(f"Use at most {MOST_TAGS} tags")
    if any(len(name) > LONGEST_TAG for name in names):
        raise ValueError(f"A tag can have at most {LONGEST_TAG} characters")
    return names


def _in_tag(letter: str) -> bool:
    # Marks (M) include the vowel signs of Hindi and other Indian languages.
    return letter.isalnum() or letter == "_" or unicodedata.category(letter).startswith("M")


# ---------- emoji ----------


def one_emoji(text: str) -> str:
    """Checks that this is a single emoji. Some have two spellings, so it returns the usual one."""
    if not emoji.is_emoji(text):
        raise ValueError("Send one emoji")
    return emoji.emojize(emoji.demojize(text))
