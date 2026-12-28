# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" LTI launches and deep linking.

Code specific to one LTI version is in its own module (`v11`); the other modules
are shared by all versions.
"""

from flask import Blueprint

bp = Blueprint('lti', __name__)

# Routes in the following are registered on `bp`, so it must be defined first.
from . import v11  # noqa: E402, F401
