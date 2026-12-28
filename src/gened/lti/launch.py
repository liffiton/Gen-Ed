# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Class, role, and session setup for LTI launches, shared by all LTI versions. """

from collections.abc import Mapping
from dataclasses import dataclass
from typing import NoReturn

from flask import abort, current_app, flash, redirect, session, url_for
from werkzeug.wrappers.response import Response

from gened.auth import (
    RoleType,
    get_auth_class,
    set_session_auth_class,
    set_session_auth_user,
)
from gened.classes import get_or_create_lti_class
from gened.db import get_db

from .deep_links import DeepLinkError, resolve_deep_link


@dataclass(frozen=True)
class LTILaunch:
    """ Data from a validated launch, independent of the LTI version used. """
    consumer_id: int  # row ID in the consumers table
    context_id: str   # class ID from the LMS
    class_name: str
    role: RoleType    # from the LMS; only used if the user has no role in the class yet


def reject_launch(code: int, detail: str | None = None) -> NoReturn:
    """ Abort a launch, leaving no one logged in. """
    session.clear()
    abort(code, detail)


def _set_up_role(user_id: int, class_id: int, role: RoleType) -> None:
    """ Give the user a role in the class if they have none.  Rejects the launch if their role is inactive.

    An existing role is never changed, as it may have been edited in this app.
    """
    db = get_db()

    role_row = db.execute(
        "SELECT * FROM roles WHERE user_id=? AND class_id=?", [user_id, class_id]
    ).fetchone()

    if not role_row:
        db.execute(
            "INSERT INTO roles(user_id, class_id, role) VALUES(?, ?, ?)",
            [user_id, class_id, role],
        )
        db.commit()
    elif not role_row['active']:
        reject_launch(403)


def log_in_launch(launch: LTILaunch, user_id: int) -> None:
    """ Log in the given user for a validated launch, creating the class and role as needed.

    The caller finds or creates the user, as each LTI version identifies users differently.
    """
    class_id = get_or_create_lti_class(launch.consumer_id, launch.context_id, launch.class_name)

    _set_up_role(user_id, class_id, launch.role)

    set_session_auth_user(user_id)
    set_session_auth_class(class_id)


def _get_landing_url() -> str:
    """ Return the URL of the page to open for a launch that is not for any specific content. """
    # Use the role stored in this app, which may differ from the one sent by the LMS.
    if get_auth_class().role == "instructor":
        return url_for("class_config.base.config_form")
    else:
        return url_for(current_app.config['DEFAULT_LOGIN_ENDPOINT'])


def redirect_into_app(link_args: Mapping[str, str]) -> Response:
    """ Redirect a launch to the content its link names, or else to the landing page for the user's role.

    The launch must already be logged in, as the content is looked up in the current class.

    `link_args` are the query args of the launched link.  If they name content
    that cannot be opened, this also flashes a warning.
    """
    try:
        deep_link = resolve_deep_link(link_args)
    except DeepLinkError as e:
        current_app.logger.warning(f"LTI deep link failed: {e} (class {get_auth_class().class_id})")
        # A failed deep link must not silently land the user on an unrelated
        # page: explain what happened on the page they are about to see.
        flash("The linked content could not be opened. It may have been deleted from this class, or a feature that provides it may be disabled.", "warning")
        deep_link = None

    return redirect(deep_link.content_url if deep_link else _get_landing_url())
