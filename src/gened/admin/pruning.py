# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import time
from sqlite3 import Row
from typing import cast

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from markupsafe import Markup
from werkzeug.wrappers.response import Response

from gened.data_deletion import delete_user_data
from gened.db import get_db
from gened.redir import safe_redirect
from gened.tables import BoolCol, Col, DataTable, DataTableSpec, NumCol, UserCol

from .component_registry import register_blueprint, register_navbar_item

PRUNING_COUNT_TTL = 3600  # 1 hour


def _invalidate_cached_pruning_count() -> None:
    if hasattr(current_app, "pruning_count"):
        delattr(current_app, "pruning_count")


def get_pruning_count() -> int:
    now = time.time()
    cached_count = getattr(current_app, "pruning_count", None)
    cached_timestamp = getattr(current_app, "pruning_timestamp", 0)

    if cached_count is not None and now - cached_timestamp < PRUNING_COUNT_TTL:
        return cast("int", cached_count)

    _candidates, num_candidates = get_candidates()

    current_app.pruning_count = num_candidates  # type: ignore[attr-defined]
    current_app.pruning_timestamp = now         # type: ignore[attr-defined]
    return num_candidates


def get_candidates() -> tuple[list[Row], int]:
    if "pruning_candidates" not in g:
        db = get_db()
        retention_time_days = current_app.config["RETENTION_TIME_DAYS"]
        g.pruning_candidates = db.execute("""
            SELECT
                id,
                json_array(display_name, auth_provider, display_extra) AS user,
                created AS "user created",
                last_query_time AS "last query",
                last_role_created_time AS "last role created",
                last_class_created_time AS "last class created",
                last_class_activity_time AS "last activity in own classes",
                last_activity AS "last activity",
                CAST(JULIANDAY(DATE('now')) - JULIANDAY(last_activity) AS INTEGER) AS "days since",
                delete_status = 'whitelisted' AS "whitelist?"
            FROM v_user_activity
            WHERE "last activity" < DATE('now', ?)
        """,
            [f"-{retention_time_days} days"],
        ).fetchall()

    num_candidates = sum(not row["whitelist?"] for row in g.pruning_candidates)

    # Update cache since we have a fresh count
    current_app.pruning_count = num_candidates  # type: ignore[attr-defined]
    current_app.pruning_timestamp = time.time()  # type: ignore[attr-defined]

    return g.pruning_candidates, num_candidates


def render_link() -> Markup:
    num_candidates = get_pruning_count()
    if num_candidates:
        return Markup("Pruning <span style='font-size: 50%;' class='tag is-rounded is-danger px-1 py-0 ml-1'>{}</span>").format(num_candidates)
    else:
        return Markup("Pruning")


bp = Blueprint('admin_pruning', __name__, url_prefix='/pruning', template_folder='templates')

register_blueprint(bp)
register_navbar_item("admin_pruning.pruning_view", render_link)


@bp.route("/")
def pruning_view() -> str:
    pruning_candidates, num_candidates = get_candidates()
    num_whitelisted = len(pruning_candidates) - num_candidates

    table_spec = DataTableSpec(
        columns=[NumCol('id'), UserCol('user'), Col('user created'), Col('last query'), Col('last role created'), Col('last class created'), Col('last activity in own classes'), Col('last activity'), NumCol('days since'), BoolCol('whitelist?', url=url_for('.set_whitelist'), reload=True)],
    )
    candidates = DataTable(display_name='Candidates', spec=table_spec, data=pruning_candidates)

    return render_template("admin_pruning.html", candidates=candidates, num_candidates=num_candidates, num_whitelisted=num_whitelisted)

@bp.route("/set_whitelist", methods=['POST'])  # just for url_for in the Javascript code
@bp.route("/set_whitelist/<int:user_id>/<int(min=0, max=1):bool_whitelist>", methods=['POST'])
def set_whitelist(user_id: int, bool_whitelist: int) -> str:
    db = get_db()

    # cannot already be deleted
    current = db.execute("SELECT delete_status FROM users WHERE id=?", [user_id]).fetchone()
    assert current['delete_status'] in ('', 'whitelisted')

    new_status = "whitelisted" if bool_whitelist else ""
    db.execute("UPDATE users SET delete_status=? WHERE id=?", [new_status, user_id])
    db.commit()
    _invalidate_cached_pruning_count()
    return "okay"


@bp.route("/delete/", methods=["POST"])
def prune_users() -> Response:
    if request.form.get("confirm_delete") != "DELETE":
        flash("Data deletion requires confirmation. Please type DELETE to confirm.", "warning")
        return safe_redirect(request.referrer, default_endpoint=".pruning_view")

    user_ids = [int(x) for x in request.form.getlist("user_ids")]

    # Get a fresh list of candidates to handle race conditions
    # (e.g. a user was whitelisted or became active after page load).
    candidates, _num_candidates = get_candidates()
    prunable_ids = {row["id"] for row in candidates if not row["whitelist?"]}

    count = 0
    for user_id in user_ids:
        if user_id not in prunable_ids:
            current_app.logger.warning(f"Skipped pruning of user {user_id}: not currently a candidate")
            continue

        delete_user_data(user_id)
        count += 1

    _invalidate_cached_pruning_count()
    flash(f"Successfully deleted {count} user(s)", "success")
    return redirect(url_for(".pruning_view"))
