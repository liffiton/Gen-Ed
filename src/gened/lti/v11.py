# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" LTI 1.1 launches, configuration, and content selection. """

import json
from typing import Any
from urllib.parse import urlparse

from flask import (
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pylti.flask import LTI  # type: ignore[import-untyped]
from pylti.flask import lti as lti_flask
from werkzeug.wrappers.response import Response

from gened.access import instructor_required
from gened.auth import LoginData, RoleType, ext_login_update_or_create
from gened.csrf import allow_cross_origin
from gened.db import get_db

from . import bp
from .deep_links import DeepLink, get_deep_link_sections
from .launch import (
    LTILaunch,
    log_in_launch,
    redirect_into_app,
    reject_launch,
)


def reload_consumers() -> None:
    db = get_db()
    # Skip consumers with a blank secret: pylti would accept launches signed with
    # an empty secret, which anyone could forge.
    consumer_rows = db.execute("SELECT * FROM consumers WHERE lti_secret != ''").fetchall()  # also excludes NULL
    consumer_dict = {
        row['lti_consumer']: {"secret": row['lti_secret']} for row in consumer_rows
    }
    current_app.config['PYLTI_CONFIG']['consumers'] = consumer_dict


# An LTI-specific error handler
def lti_error(exception: dict[str, Any]) -> tuple[str, int]:
    """Log the error and render a simple error page."""
    current_app.logger.error(f"LTI exception: {exception['exception']=} {exception['kwargs']=} {exception['args']=}")
    return "There was an LTI communication error", 500


def make_ext_id(consumer_key: str, lti_user_id: str, email: str | None) -> str:
    """ Return the ID used in auth_external for a user launching via LTI 1.1.

    These are stored for existing users, so the format must not change.  A missing
    email is included as the text "None", which is distinct from an empty one.
    """
    return f"{consumer_key}_{lti_user_id}_{email}"


def _is_selection_launch() -> bool:
    """ Return True if the current launch is to select content to link in the LMS. """
    return session.get("lti_message_type") == "ContentItemSelectionRequest"


def _validate_launch() -> tuple[LTILaunch, LoginData]:
    """Read LTI session data, run sanity checks, and return validated launch and user data."""
    authenticated = session.get("lti_authenticated", False)
    lti_message_type = session.get("lti_message_type")
    raw_role = session.get("roles", "").lower()
    full_name = session.get("lis_person_name_full", None)
    email = session.get("lis_person_contact_email_primary", None)
    lti_user_id = session.get("user_id", "")
    lti_consumer = session.get("oauth_consumer_key", "")
    lti_context_id = session.get("context_id", "")
    class_name = session.get("context_label", "")

    current_app.logger.debug(f"LTI login: {lti_consumer=} {lti_message_type=} {full_name=} {email=} {raw_role=} {class_name=}")

    if not authenticated:
        current_app.logger.warning("LTI login not authenticated.")
        reject_launch(403)

    if not lti_user_id or not lti_consumer or not lti_context_id or not class_name:
        current_app.logger.warning(f"LTI login missing one of: {lti_user_id=} {lti_consumer=} {lti_context_id=} {class_name=}")
        reject_launch(400)

    if not full_name and (not email or '@' not in email):
        current_app.logger.warning(f"LTI login missing name or email: {lti_consumer=} {full_name=} {email=}")
        reject_launch(400, "LTI login missing name and email (at least one required).")

    role: RoleType
    instructor_role_substrs = ["instructor", "teachingassistant"]
    if any(substr in raw_role for substr in instructor_role_substrs):
        role = "instructor"
    else:
        role = "student"

    if _is_selection_launch():
        if role != "instructor":
            current_app.logger.warning("LTI login requests content item selection, but role != 'instructor'")
            reject_launch(400)
        if 'content_item_return_url' not in session:
            current_app.logger.warning("LTI login requests content item selection, but session does not contain 'content_item_return_url'")
            reject_launch(400)

    # The consumer must exist: pylti verified the launch signature against the
    # registered consumers, so this key is guaranteed to be present in the table.
    consumer_row = get_db().execute(
        "SELECT id FROM consumers WHERE lti_consumer=?", [lti_consumer]
    ).fetchone()

    launch = LTILaunch(
        consumer_id=consumer_row['id'],
        context_id=lti_context_id,
        class_name=class_name,
        role=role,
    )
    user_data = LoginData(
        ext_id=make_ext_id(lti_consumer, lti_user_id, email),
        email=email,
        full_name=full_name,
    )
    return launch, user_data


def _record_launch(consumer_id: int) -> None:
    """ Record the time of a successful launch, to show which consumers are in use. """
    db = get_db()
    db.execute("UPDATE consumers SET last_launch=CURRENT_TIMESTAMP WHERE id=?", [consumer_id])
    db.commit()


# Handles LTI 1.0/1.1 initial request / login
# https://github.com/mitodl/pylti/blob/master/pylti/flask.py
# https://github.com/mitodl/mit_lti_flask_sample
@bp.route("/", methods=['POST'])
@allow_cross_origin  # launches are cross-site POSTs from the LMS, authenticated by OAuth signature
@lti_flask(request='initial', error=lti_error)  # type: ignore[untyped-decorator]
def lti_login(lti: LTI) -> Response:  # noqa: ARG001 (unused argument required by lti_flask decorator)
    launch, user_data = _validate_launch()
    # LTI users given 0 tokens by default -- should only ever use API key registered w/ LTI consumer
    user_row = ext_login_update_or_create('lti', user_data, query_tokens=0)
    log_in_launch(launch, user_row['id'])
    _record_launch(launch.consumer_id)

    if _is_selection_launch():  # instructors only; checked in _validate_launch()
        # The selection page reads content_item_return_url from the session
        # (pylti stored it from the OAuth-verified launch).
        return redirect(url_for(".lti_content_select"))

    # The LMS launches a saved deep link's stored URL, whose query args name the item.
    return redirect_into_app(request.args)


def _make_content_items(deep_link: DeepLink) -> str:
    """ Return the `content_items` JSON to send to the LMS to add the given link. """
    # https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.content_item
    content_item = {
        "@type": "LtiLinkItem",
        "@id": f"gened_{deep_link.table.name}_{deep_link.item.row_id}_{deep_link.link.key}",
        "text": deep_link.title,
        "url": deep_link.launch_url,
        "mediaType": "application/vnd.ims.lti.v1.ltilink",
        "placementAdvice": {"presentationDocumentTarget": "window"},
    }
    return json.dumps({
        "@context": "http://purl.imsglobal.org/ctx/lti/v1/ContentItem",
        "@graph": [content_item],
    }, indent=2)


@bp.route("/content_select")
@instructor_required
def lti_content_select() -> Response | str:
    """ LTI deep-link content selection page (single-select, single-step).

    This page renders in a small dialog inside the LMS (iframe), so the
    template is a standalone document.  The page's form posts directly to the
    LMS's content_item_return_url (stored in the session by pylti at launch);
    there is no POST to this app.
    """
    return_url = session.get('content_item_return_url')
    if not return_url:
        flash("No LTI content selection launch in progress.", "warning")
        return redirect(url_for("class_config.base.config_form"))
    # The LTI spec requires an absolute http(s) URL; reject anything else (e.g. javascript:)
    # so a misconfigured or malicious registered LMS cannot control the form's action.
    if urlparse(return_url).scheme not in ('http', 'https'):
        session.pop('content_item_return_url', None)
        flash("LTI content selection launch did not provide a valid return URL.", "warning")
        return redirect(url_for("class_config.base.config_form"))

    return render_template(
        "lti_content_select.html",
        return_url=return_url,
        sections=get_deep_link_sections(),
        make_content_items=_make_content_items,
    )


@bp.route("/config.xml")
def lti_config() -> tuple[str, int, dict[str, str]]:
    return render_template("lti_config.xml"), 200, {'Content-Type': 'text/xml'}


#@bp.route("debug", methods=['GET'])
#@lti(request='session')
#def lti_debug(lti: LTI):
#    return {var: session[var] for var in session}
