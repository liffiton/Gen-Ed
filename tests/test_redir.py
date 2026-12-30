# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import pytest
from flask import Flask

from gened.redir import safe_redirect


@pytest.mark.parametrize(("target", "expected"), [
    # Local targets
    ('/path/?a=1&b=/x//y#frag', '/path/?a=1&b=/x//y#frag'),
    ('http://localhost/path/?a=1', '/path/?a=1'),  # absolute, as in request.referrer
    # External targets: use the default endpoint
    ('https://malicious.site/login', '/auth/login'),
    ('//malicious.site', '/auth/login'),
    # Malformed target: use the default endpoint
    ('http://[malicious.site', '/auth/login'),
    # Local according to urljoin(), but external in browsers: must be made unambiguously local
    ('///malicious.site', '/malicious.site'),
    ('////malicious.site', '/malicious.site'),
    ('/\\malicious.site', '/malicious.site'),
])
def test_safe_redirect(app: Flask, target: str, expected: str) -> None:
    with app.test_request_context():
        assert safe_redirect(target, 'auth.login').location == expected
