# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Interface and registry for personal data deletion handlers.

This module defines the interface that Gen-Ed applications must implement
for handling personal data deletion and provides the registration mechanism
for those handlers.
"""

import datetime as dt

from .component_registry import get_registered_components
from .db import get_db
from .models import get_default_model_id


def close_class(class_id: int) -> None:
    """Clear a class's identifying data and materials, and disable it.

    This does not affect users' roles or usage data.  It is for classes that have
    (or are about to have) no users left.

    Does not commit; the caller must do so.
    """
    db = get_db()

    # Clear all config items (of any type), as names and configs may contain personal information
    db.execute("""
        UPDATE config_items
        SET name = '[deleted]' || id,
            config = '{}'
        WHERE class_id = ?
    """, [class_id])

    db.execute("UPDATE classes SET name = '[deleted]', enabled = 0 WHERE id = ?", [class_id])

    # Removing the LTI link means a later launch from the LMS will create a new class
    db.execute("DELETE FROM classes_lti WHERE class_id = ?", [class_id])
    db.execute("DELETE FROM classes_user WHERE class_id = ?", [class_id])


def _release_created_classes(user_id: int) -> None:
    """Remove a user's personal data from classes they created, leaving the classes in place for any other users."""
    db = get_db()

    # Existing users can still use the access link, but nobody new can register.
    db.execute("""
        UPDATE classes_user
        SET creator_user_id = -1,
            llm_api_key = '',
            link_reg_expires = ?
        WHERE creator_user_id = ?
    """, [dt.date.min, user_id])


def _delete_custom_models(user_id: int) -> None:
    """Delete a user's custom models, switching any classes that use them to the default model."""
    db = get_db()

    # An admin's custom model may be used in a class they did not create, so check all classes.
    # Clear their API keys, too, so a key for the custom endpoint is never sent to the default model's provider.
    db.execute("""
        UPDATE classes_user
        SET model_id = ?,
            llm_api_key = ''
        WHERE model_id IN (SELECT id FROM models WHERE owner_id = ?)
    """, [get_default_model_id(), user_id])
    db.execute("DELETE FROM models WHERE owner_id = ?", [user_id])


def delete_user_data(user_id: int) -> None:
    """Delete/anonymize all personal data for the given user.

    Other users' data is not affected.  Classes the user created remain for any
    other users in them, but any class left with no users is closed.
    """
    db = get_db()

    # Must be collected before the user is unlinked from them
    class_rows = db.execute("""
        SELECT class_id FROM roles WHERE user_id = ?
        UNION
        SELECT class_id FROM classes_user WHERE creator_user_id = ?
    """, [user_id, user_id]).fetchall()

    _release_created_classes(user_id)

    # Deactivate all roles
    db.execute("UPDATE roles SET user_id = -1, active = 0 WHERE user_id = ?", [user_id])

    _delete_custom_models(user_id)

    # Anonymize and deactivate user account
    db.execute("""
        UPDATE users
        SET full_name = '[deleted]',
            email = '[deleted]',
            auth_name = '[deleted]',
            last_class_id = NULL,
            query_tokens = 0,
            delete_status = 'deleted'
        WHERE id = ?
    """, [user_id])

    # Remove auth entries
    db.execute("DELETE FROM auth_local WHERE user_id = ?", [user_id])
    db.execute("DELETE FROM auth_external WHERE user_id = ?", [user_id])

    # Call component-specific data deletion handler(s)
    for component in get_registered_components():
        if handler := component.deletion_handler:
            handler.delete_user_data(user_id)

    # Close any of the user's classes that now have no users (deactivated users still count)
    for row in class_rows:
        class_id = row['class_id']
        if not db.execute("SELECT 1 FROM roles WHERE class_id = ? AND user_id != -1 LIMIT 1", [class_id]).fetchone():
            close_class(class_id)

    db.commit()


def delete_class_data(class_id: int) -> None:
    """Delete/anonymize all data for the given class, including all users' data in it, and close the class."""
    db = get_db()

    # Call component-specific data deletion handler(s)
    for component in get_registered_components():
        if handler := component.deletion_handler:
            handler.delete_class_data(class_id)

    # Remove all users from the class
    db.execute("UPDATE roles SET user_id = -1, active = 0 WHERE class_id = ?", [class_id])
    db.execute("UPDATE users SET last_class_id = NULL WHERE last_class_id = ?", [class_id])

    close_class(class_id)

    db.commit()
