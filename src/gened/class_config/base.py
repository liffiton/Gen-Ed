# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import asyncio
import datetime as dt
import json
from typing import Any
from urllib.parse import urlparse

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.wrappers.response import Response

from gened.access import Access, check_access, control_blueprint_access
from gened.auth import get_auth, get_auth_class
from gened.component_registry import get_registered_components
from gened.db import get_db
from gened.llm import LLM, get_models, with_llm
from gened.redir import safe_redirect

from .access_links import AccessLink, v2_generate_new_key
from .config_table import create_blueprint
from .types import ConfigItem, ConfigTable

bp = Blueprint('base', __name__, template_folder='templates')


def build_blueprint() -> Blueprint:
    """ Build a new blueprint for class_config.
    We must create a new blueprint here so that we aren't trying to register
    new routes on a global blueprint object, which will fail during testing (as
    this will be called numerous times across the tests).
    """
    new_bp = Blueprint('class_config', __name__, template_folder='templates')

    # Apply instructor_required to protect all class_config blueprint endpoints.
    control_blueprint_access(new_bp, Access.INSTRUCTOR)

    # Add all routes from this module
    new_bp.register_blueprint(bp)

    config_table_bp = create_blueprint()
    new_bp.register_blueprint(config_table_bp)

    return new_bp


def _get_instructor_courses(user_id: int, current_class_id: int, item_type: str) -> list[dict[str, int | str | list[dict[str, int | str]]]]:
    """ Get other courses where the user is an instructor. """
    db = get_db()
    course_rows = db.execute("""
        SELECT c.id, c.name
        FROM classes c
        JOIN roles r ON c.id = r.class_id
        WHERE r.user_id = ?
          AND r.role = 'instructor'
          AND r.active = 1
          AND c.id != ?
        ORDER BY c.name
    """, [user_id, current_class_id]).fetchall()

    # Fetch items for each eligible course to display in the copy modal
    instructor_courses_data = []
    for course in course_rows:
        course_items = db.execute(
            "SELECT id, name FROM config_items WHERE class_id=? AND item_type=? ORDER BY class_order",
            [course['id'], item_type],
        ).fetchall()
        instructor_courses_data.append({
            'id': course['id'],
            'name': course['name'],
            'items': [{'id': item['id'], 'name': item['name']} for item in course_items]
        })

    return instructor_courses_data


def get_table_template_context(table: ConfigTable[ConfigItem]) -> dict[str, Any]:
    """ Returns a dictionary of context variables to be used within the config screen template. """
    db = get_db()
    auth = get_auth()
    cur_class = get_auth_class()
    class_id = cur_class.class_id

    items = db.execute("""
        SELECT id, name, CAST(available AS TEXT) AS available
        FROM config_items
        WHERE class_id=? AND item_type=?
        ORDER BY class_order
    """, [class_id, table.name]).fetchall()
    items = [dict(c) for c in items]  # for conversion to json

    # add pre-generated URLs for actions and share links
    # (done here b/c it's awkward to do this in the template with some info from Jinja and some from JS)
    for item in items:
        item['url_edit'] = url_for('class_config.table.crud.edit_item_form', table_name=table.name, item_id=item['id'])
        item['url_copy'] = url_for('class_config.table.crud.copy_item', table_name=table.name, item_id=item['id'])
        item['url_delete'] = url_for('class_config.table.crud.delete_item', table_name=table.name, item_id=item['id'])
        item['share_links'] = []
        for share_link in table.share_links:
            if check_access(*share_link.extra_requirements):
                item['share_links'].append({
                    'url': share_link.render_url(item),
                    'label': share_link.label}
                )

    assert auth.user
    copyable_courses = _get_instructor_courses(auth.user.id, class_id, table.name)

    return {
        "table": table,
        "item_data": items,
        "copyable_courses": copyable_courses
    }


@bp.route("/")
def config_form() -> str:
    db = get_db()

    cur_class = get_auth_class()
    class_id = cur_class.class_id

    class_row = db.execute("""
        SELECT classes.id, classes.name, classes.enabled, classes_user.link_key, classes_user.link_reg_expires, classes_user.link_anon_login, classes_user.llm_api_key, classes_user.model_id
        FROM classes
        LEFT JOIN classes_user
          ON classes.id = classes_user.class_id
        WHERE classes.id=?
    """, [class_id]).fetchone()

    link = None
    nologin_links = []

    if class_row['link_key'] is not None:
        link = AccessLink.from_row(class_row)

        if link.key.startswith("v2."):
            nologin_links = [
                link.get_url(counter=i) for i in range(1, 1001)
            ]

    models = get_models(plus_id=class_row['model_id'])

    # Add config sections for registered components
    extra_sections_data = []
    components = get_registered_components()
    for component in components:
        if not (config_table := component.config_table):
            continue
        if not check_access(*config_table.availability_requirements):
            continue

        extra_section = {
            'template_name': 'config_table_fragment.html',
            'ctx': get_table_template_context(config_table),
        }
        extra_sections_data.append(extra_section)

    toggleable_components = [c for c in components if not c.always_enabled]

    return render_template(
        "instructor_class_config.html",
        class_row=class_row,
        link=link,
        user_is_creator=cur_class.user_is_creator,
        models=models,
        components=toggleable_components,
        extra_sections_data=extra_sections_data,
        nologin_links=nologin_links
    )


@bp.route("/regenerate_key", methods=["POST"])
def regenerate_link_key() -> Response:
    db = get_db()

    # only trust class_id from auth, not from user
    cur_class = get_auth_class()
    class_id = cur_class.class_id

    # generate a new, unique, unguessable link key
    # currently on version 2 of this feature
    link_key = v2_generate_new_key()

    db.execute("UPDATE classes_user SET link_key=? WHERE class_id=?", [link_key, class_id])
    db.commit()
    flash("Class access links regenerated / old links invalidated.", "success")

    return safe_redirect(request.referrer, default_endpoint="profile.main")


@bp.route("/save/access", methods=["POST"])
def save_access_config() -> Response:
    db = get_db()

    # only trust class_id from auth, not from user
    cur_class = get_auth_class()
    class_id = cur_class.class_id

    if 'is_user_class' in request.form:
        # only present for user classes, not LTI
        link_reg_active = request.form['link_reg_active']
        if link_reg_active == "disabled":
            new_date = str(dt.date.min)
        elif link_reg_active == "enabled":
            new_date = str(dt.date.max)
        else:
            new_date = request.form['link_reg_expires']

        class_link_anon_login = 1 if 'class_link_anon_login' in request.form else 0
        db.execute("UPDATE classes_user SET link_reg_expires=?, link_anon_login=? WHERE class_id=?", [new_date, class_link_anon_login, class_id])

    class_enabled = 1 if 'class_enabled' in request.form else 0
    db.execute("UPDATE classes SET enabled=? WHERE id=?", [class_enabled, class_id])
    db.commit()
    flash("Class access configuration updated.", "success")

    return safe_redirect(request.referrer, default_endpoint="profile.main")

@bp.route("/save/llm", methods=["POST"])
def save_llm_config() -> Response:
    db = get_db()

    # only trust class_id from auth, not from user
    cur_class = get_auth_class()
    class_id = cur_class.class_id

    # only class creators can edit LLM config
    if not cur_class.user_is_creator:
        abort(403)

    if 'clear_llm_api_key' in request.form:
        db.execute("UPDATE classes_user SET llm_api_key='' WHERE class_id=?", [class_id])
        db.commit()
        flash("Class API key cleared.", "success")

    elif 'save_llm_form' in request.form:
        # validate specified model (the class can keep its current model even if it is now inactive)
        model_id = int(request.form['model_id'])
        class_row = db.execute("SELECT model_id FROM classes_user WHERE class_id=?", [class_id]).fetchone()
        valid_models = get_models(plus_id=class_row['model_id'])
        if not any(model_id == m['id'] for m in valid_models):
            flash("Invalid model.", "danger")
            return safe_redirect(request.referrer, default_endpoint="profile.main")

        if 'llm_api_key' in request.form:
            db.execute("UPDATE classes_user SET llm_api_key=? WHERE class_id=?", [request.form['llm_api_key'], class_id])
        db.execute("UPDATE classes_user SET model_id=? WHERE class_id=?", [model_id, class_id])
        db.commit()
        flash("Class language model configuration updated.", "success")

    return safe_redirect(request.referrer, default_endpoint="profile.main")


@bp.route("/test_llm", methods=["POST"])
@with_llm(spend_token=False)
def test_llm(llm: LLM) -> str:
    response, response_txt = asyncio.run(llm.get_completion(prompt="Please write 'OK'"))

    if 'error' in response:
        auth = get_auth()
        current_app.logger.warning(f"LLM test failed for user {auth.user_id}. Response: {response}")
        return f"<b>Error:</b><br>{response_txt}"
    else:
        if response_txt != "OK":
            current_app.logger.error(f"LLM check had no error but responded not 'OK'?  Response: {response_txt}")
        return "ok"


@bp.route("/save/component_enabled", methods=["POST"])
def save_component_enabled() -> Response:
    db = get_db()

    # only trust class_id from auth, not from user
    cur_class = get_auth_class()
    class_id = cur_class.class_id

    # get a setting for every toggleable component (unset checkboxes send nothing, so we use a default of False)
    components = get_registered_components()
    component_form = {}
    for component in components:
        if component.always_enabled:
            continue

        component_form[component.name] = request.form.get(f"{component.name}_enabled", False)

        for feature in component.features:
            feature_name = f"{component.name}:{feature.name}"
            component_form[feature_name] = request.form.get(f"{feature_name}_enabled", False)

    # update all settings in the DB
    for name, value in component_form.items():
        if value:
            # Default is enabled, so store nothing.
            db.execute("DELETE FROM class_components WHERE class_id=? AND component_name=?", [class_id, name])
        else:
            # Record that this component is disabled.
            db.execute("""
                INSERT INTO class_components(class_id, component_name, enabled)
                VALUES(?, ?, 0)
                ON CONFLICT DO UPDATE SET enabled=0
            """, [class_id, name])
    db.commit()

    return safe_redirect(request.referrer, default_endpoint="profile.main")


def _lti_select_options(table: ConfigTable[Any], class_id: int | None, app_title: str) -> list[dict[str, str]]:
    """ Build the LTI content-select options for one config table.

    One option per (item, share-link) pair, each carrying a pre-built
    `content_items` JSON payload.  All items are offered, including those not
    yet available and those hidden from students; they are labeled as such so
    it doesn't surprise the instructor (a deep link to a not-yet-available
    item still works).
    """
    db = get_db()
    # item id -> (available date, is available), using the same UTC+12 threshold
    # as ConfigTable.get_items(available_only=True)
    avail_rows = db.execute(
        "SELECT id, available, available <= date('now', '+12 hours') AS is_available "
        "FROM config_items WHERE class_id=? AND item_type=?",
        [class_id, table.name],
    ).fetchall()
    avail_by_id: dict[int, tuple[str, bool]] = {
        row['id']: (row['available'], bool(row['is_available'])) for row in avail_rows
    }

    options: list[dict[str, str]] = []
    for item in table.get_items():  # all items, incl. not-yet-available
        for link in table.share_links:
            if not check_access(*link.extra_requirements):
                continue

            # https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.content_item
            content_item = {
                "@type": "LtiLinkItem",
                "@id": f"gened_{table.name}_{item.row_id}_{link.key}",
                "text": f"{app_title}: {link.label} – {item.name}",  # noqa: RUF001 (en dash is intentional; shown in the LMS)
                "url": url_for("lti.lti_login", _external=True, dl_table=table.name, dl_link=link.key, content_id=item.row_id),
                "mediaType": "application/vnd.ims.lti.v1.ltilink",
                "placementAdvice": {"presentationDocumentTarget": "window"},
            }
            label = f"{item.name} — {link.label}"
            if item.row_id is not None:
                avail = avail_by_id.get(item.row_id)
                if avail is not None and not avail[1]:
                    if str(avail[0]) == "9999-12-31":  # sentinel date used to hide an item from students
                        label += " (hidden from students)"
                    else:
                        label += f" (not yet available; available {avail[0]})"
            options.append({
                'value': f"{table.name}:{link.key}:{item.row_id}",
                'label': label,
                'content_items': json.dumps({
                    "@context": "http://purl.imsglobal.org/ctx/lti/v1/ContentItem",
                    "@graph": [content_item],
                }, indent=2),
            })
    return options


@bp.route("/lti_content_select")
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

    app_title = current_app.config['APPLICATION_TITLE']
    auth = get_auth()
    class_id = auth.cur_class.class_id if auth.cur_class else None
    sections: list[dict[str, Any]] = []
    for component in get_registered_components():
        table = component.config_table
        if table is None or not check_access(*table.availability_requirements):
            continue
        options = _lti_select_options(table, class_id, app_title)
        if options:
            sections.append({'display_name': table.display_name, 'options': options})

    return render_template("lti_content_select.html", return_url=return_url, sections=sections)
