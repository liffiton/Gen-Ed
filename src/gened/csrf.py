# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" CSRF protection by rejecting cross-origin, state-changing browser requests.

Uses headers set by the browser (Sec-Fetch-Site, falling back to Origin), so no
tokens are needed in forms or scripts.  See https://words.filippo.io/csrf/

GET, HEAD, and OPTIONS requests are always allowed, so routes accepting them
should not make sensitive changes.
"""

from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import urlsplit

from flask import Flask, abort, current_app, request

F = TypeVar("F", bound=Callable[..., Any])

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_exempt_views: set[Callable[..., Any]] = set()


def allow_cross_origin(view: F) -> F:
    """ Exempt a view from the cross-origin check.

    Only for endpoints that must accept cross-site POSTs *and* authenticate the
    request itself (e.g., by signature).  Must be placed directly below the
    route decorator(s), so that it receives the function Flask registers.
    """
    _exempt_views.add(view)
    return view


def is_exempt(app: Flask, endpoint: str | None) -> bool:
    """ Return True if the given endpoint's view is marked with @allow_cross_origin. """
    if endpoint is None:  # no matching route
        return False
    return app.view_functions.get(endpoint) in _exempt_views


def _is_same_origin() -> bool:
    """ Return True if the current request is not a cross-origin browser request. """
    fetch_site = request.headers.get("Sec-Fetch-Site")
    if fetch_site is not None:
        # 'none' == directly initiated by the user (e.g., a bookmark)
        return fetch_site in ("same-origin", "none")

    # Older browsers, or plain HTTP to a host other than localhost.
    origin = request.headers.get("Origin")
    if origin is None:
        # Neither header: not from a modern browser, so not a CSRF risk.
        return True
    # An opaque origin ("null") has no netloc and must never match, even if
    # request.host is also empty (as it is when the Host header is invalid).
    netloc = urlsplit(origin).netloc
    return netloc != "" and netloc == request.host


def _check_cross_origin() -> None:
    if request.routing_exception is not None:
        # No view will run; let Flask issue its redirect (e.g., /lti -> /lti/) or error.
        return

    if request.method in _SAFE_METHODS or is_exempt(current_app, request.endpoint):
        return

    if not _is_same_origin():
        current_app.logger.warning(
            "Rejected cross-origin request: %s %r (Sec-Fetch-Site=%r, Origin=%r, Host=%r)",
            request.method, request.path,
            request.headers.get("Sec-Fetch-Site"), request.headers.get("Origin"), request.host,
        )
        abort(403)


def init_app(app: Flask) -> None:
    app.before_request(_check_cross_origin)
