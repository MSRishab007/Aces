"""The kinds of message, and a plain sentence for each.

To add a kind, such as a poll, its module calls `add_kind` once and then `chat.post`:

    add_kind("poll", lambda message, name: f"{name(message.sender_id)} started a poll")

Every message is sent to the app with its sentence. An app that is too old to know the
kind shows the sentence instead. It is also used in the group list and in notifications.
"""

from collections.abc import Callable
from uuid import UUID

from app.chat.models import NOTICE, TEXT, Message
from app.chat.words import without_ids

# Gives a person's name from their ID.
NameOf = Callable[[UUID | str], str]
Sentence = Callable[[Message, NameOf], str]

_kinds: dict[str, Sentence] = {}


def add_kind(kind: str, sentence: Sentence) -> None:
    _kinds[kind] = sentence


def sentence_for(message: Message, name: NameOf) -> str:
    if message.deleted_at:
        return "This message was deleted"
    if message.kind not in _kinds:
        return "Update Aces to see this"
    return _kinds[message.kind](message, name)


# ---------- notices ----------

# Notices are saved as events, not sentences, so the app can show them in any language.
# `by` is the person who did it and `user_id` is the person it happened to.
_notices: dict[str, Callable[[dict, NameOf], str]] = {
    "created": lambda d, name: f"{name(d['by'])} created the group",
    "joined": lambda d, name: f"{name(d['user_id'])} joined",
    "left": lambda d, name: f"{name(d['user_id'])} left",
    "removed": lambda d, name: f"{name(d['by'])} removed {name(d['user_id'])}",
    "renamed": lambda d, name: f"{name(d['by'])} changed the group name to {d['name']}",
    "module_on": lambda d, name: f"{name(d['by'])} switched on {d['module'].title()}",
    "module_off": lambda d, name: f"{name(d['by'])} switched off {d['module'].title()}",
}


def _notice(message: Message, name: NameOf) -> str:
    event = _notices.get(message.data.get("event"))
    return event(message.data, name) if event else "The group was updated"


add_kind(TEXT, lambda message, name: without_ids(message.text, name))
add_kind(NOTICE, _notice)
