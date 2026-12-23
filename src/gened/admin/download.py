# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

# ruff: noqa: FBT003 - positional Boolean arguments are fine for EncryptionStatus

import datetime as dt
import platform
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from flask import (
    Blueprint,
    current_app,
    send_file,
)
from markupsafe import Markup
from werkzeug.wrappers.response import Response

from gened.db_admin import backup_db

from .component_registry import register_blueprint, register_navbar_item


@dataclass(frozen=True)
class EncryptionStatus:
    """Status of database download encryption."""
    encrypted: bool
    reason: str | None = None  # reason provided if not encrypted

def get_encryption_status() -> EncryptionStatus:
    if platform.system() == "Windows":
        return EncryptionStatus(False, "Encryption unavailable on Windows servers.")
    elif not current_app.config.get('AGE_PUBLIC_KEY'):
        return EncryptionStatus(False, "No encryption key configured, AGE_PUBLIC_KEY not set.")
    else:
        return EncryptionStatus(True)


def render_link() -> Markup:
    status = get_encryption_status()
    if status.encrypted:
        return Markup("""
            Download DB
            <span class="ml-2 icon-text px-1 has-text-success-dark" title="Download will be encrypted">
              <svg class="icon" aria-hidden="true">
                <use href="#svg_admin_check" />
              </svg>
            </span>
        """)
    else:
        return Markup("""
            Download DB
            <span class="ml-2 icon-text px-2 tag is-warning" title="{}">
              <svg class="icon is-small" aria-hidden="true">
                <use href="#svg_admin_alert" />
              </svg>
              <span class="text" style="margin-left: -0.4em;">&nbsp;&nbsp;unencrypted</span>
            </span>
        """).format(status.reason)


bp = Blueprint('admin_download', __name__, url_prefix='/get_db', template_folder='templates')

register_blueprint(bp)
register_navbar_item("admin_download.get_db_file", render_link, right=True)


@bp.route("/")
def get_db_file() -> Response:
    db_name = current_app.config['DATABASE_NAME']
    db_basename = Path(db_name).stem
    timestamp = dt.datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 - a timezone-unaware object is fine here
    dl_name = f"{db_basename}_{timestamp}.db"

    if platform.system() == "Windows":
        # Slightly unsafe way to do it, because the file may be written while
        # send_file is sending it.  Temp file issues make it hard to do
        # otherwise on Windows, though, and no one should run a production
        # server for this on Windows, anyway.
        if current_app.config.get('AGE_PUBLIC_KEY'):
            current_app.logger.warning("Database download on Windows does not support encryption")
        return send_file(current_app.config['DATABASE'],
                        mimetype='application/vnd.sqlite3',
                        as_attachment=True, download_name=dl_name)
    else:
        # Use the instance folder because the system temp folder may be too small
        # (e.g., a RAM-backed tmpfs), and an encrypted backup temporarily needs
        # space for two full copies of the database.
        db_backup_file = NamedTemporaryFile(dir=current_app.instance_path)  # noqa: SIM115 - can't use a context manager here b/c file object is needed after return and closed later
        backup_db(Path(db_backup_file.name))
        if current_app.config.get('AGE_PUBLIC_KEY'):
            dl_name += '.age'
        return send_file(db_backup_file,
                        mimetype='application/vnd.sqlite3',
                        as_attachment=True, download_name=dl_name)

