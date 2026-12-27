# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Loading and saving individual chats. """

from typing import Any

import msgspec
from flask import current_app

from gened.app_data import DataAccessError
from gened.auth import get_auth
from gened.db import get_db

from .data import chats_data_source
from .data_types import ChatData, GuidedAnalysis


def get_chat(chat_id: int) -> ChatData:
    """ Load a chat, checking only that the current user may *view* it.
    Use can_post_to_chat() (in chat.py) before modifying it or sending it to an LLM.
    """
    chat_row = chats_data_source.get_row(chat_id)

    chat_json = chat_row['chat_json']

    try:
        chat_data = msgspec.json.decode(chat_json, type=ChatData)
    except msgspec.DecodeError as e:
        current_app.logger.error(f"Failed to decode chat {chat_id} from database. Error: {e}")
        raise DataAccessError from e

    return msgspec.structs.replace(
        chat_data,
        id=chat_id,
        user_id=chat_row['user_id'],
        user_json=chat_row['user'],
        class_id=chat_row['class_id'],
        class_name=chat_row['class_name'],
    )


def insert_chat(chat_data: ChatData) -> int:
    """ Record the given new chat in the database, for the current user and class.  Returns its id. """
    auth = get_auth()
    user_id = auth.user_id
    role_id = auth.cur_class.role_id if auth.cur_class else None

    db = get_db()
    cur = db.execute(
        "INSERT INTO chats (user_id, role_id, chat_json) VALUES (?, ?, ?)",
        [user_id, role_id, msgspec.json.encode(chat_data).decode()]
    )
    new_row_id = cur.lastrowid

    db.commit()

    assert new_row_id is not None
    return new_row_id


class ChatChangedError(Exception):
    """ A chat could not be updated because its stored messages have changed. """


def save_new_messages(chat: ChatData, *, num_saved: int) -> None:
    """ Save a chat's messages and usages, after adding to the `num_saved` messages it had when it was loaded.

    Raises ChatChangedError, saving nothing, if the stored chat has changed since then.
    """
    _update_chat(chat, {'messages': chat.messages, 'usages': chat.usages}, num_saved=num_saved)


def save_analysis(chat: ChatData, analysis: GuidedAnalysis) -> None:
    """ Save an analysis of a chat.  All of the chat's messages must already be saved.

    Raises ChatChangedError, saving nothing, if the stored chat no longer matches the messages that were analyzed.
    """
    _update_chat(chat, {'analysis': analysis}, num_saved=len(chat.messages))


def _update_chat(chat: ChatData, changes: dict[str, Any], *, num_saved: int) -> None:
    """ Save changes to the given fields of a chat, but only if it still has `num_saved` messages in the database.

    The same chat can be used by several requests at once (e.g., from two tabs,
    or if the user sends a message during an analysis), and it can be deleted
    (which removes its messages) at any time.  The check keeps those changes
    from being overwritten.  Messages are only ever added, so checking their
    number is enough.

    Raises ChatChangedError, saving nothing, if the check fails.
    """
    assert chat.id is not None  # it must have been loaded from the database

    db = get_db()
    # json_patch() leaves any fields not in `changes` as they are.  It replaces lists entirely, but it merges
    # nested objects, so those must be encoded with all of their fields (no omit_defaults) to replace old values.
    cur = db.execute(
        "UPDATE chats SET chat_json=json_patch(chat_json, ?) WHERE id=? AND json_array_length(chat_json, '$.messages')=?",
        [msgspec.json.encode(changes).decode(), chat.id, num_saved]
    )
    db.commit()
    if cur.rowcount != 1:
        raise ChatChangedError
