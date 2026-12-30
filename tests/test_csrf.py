# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import pytest

from tests.conftest import AppClient
from tests.test_lti import LTIConsumer

# The test client's requests use "Host: localhost"

ALLOWED_HEADERS: list[dict[str, str]] = [
    {},  # not a modern browser
    {'Sec-Fetch-Site': 'same-origin'},
    {'Sec-Fetch-Site': 'none'},
    {'Sec-Fetch-Site': 'same-origin', 'Origin': 'https://proxied.example.com'},  # Sec-Fetch-Site takes precedence
    {'Origin': 'http://localhost'},
    {'Origin': 'https://localhost'},  # scheme is not compared
]

REJECTED_HEADERS = [
    {'Sec-Fetch-Site': 'cross-site'},
    {'Sec-Fetch-Site': 'same-site'},  # e.g., a sibling subdomain
    {'Origin': 'https://evil.example.com'},
    {'Origin': 'http://localhost:8080'},  # port must match
    {'Origin': 'null'},
]


def _is_logged_in(client: AppClient) -> bool:
    return client.get('/profile/').status_code == 200


@pytest.mark.parametrize('headers', ALLOWED_HEADERS)
def test_post_allowed(client: AppClient, headers: dict[str, str]) -> None:
    client.login()
    assert _is_logged_in(client)
    response = client.post('/auth/logout', headers=headers)
    assert response.status_code == 302
    assert not _is_logged_in(client)


@pytest.mark.parametrize('headers', REJECTED_HEADERS)
def test_post_rejected(client: AppClient, headers: dict[str, str]) -> None:
    client.login()
    response = client.post('/auth/logout', headers=headers)
    assert response.status_code == 403
    assert _is_logged_in(client)  # the view did not run


def test_opaque_origin_rejected_with_invalid_host(client: AppClient) -> None:
    """ Werkzeug gives an empty request.host for an invalid Host, which must not match "null". """
    response = client.post('/auth/logout', headers={'Host': 'my_app:8080', 'Origin': 'null'})
    assert response.status_code == 403


def test_get_allowed(client: AppClient) -> None:
    """ Links from other sites must keep working. """
    headers = {'Sec-Fetch-Site': 'cross-site', 'Origin': 'https://evil.example.com'}
    client.login()
    assert client.get('/profile/', headers=headers).status_code == 200


def test_lti_launch_exempt(client: AppClient) -> None:
    """ LTI launches are cross-site POSTs from the LMS. """
    uri, headers, body = LTIConsumer('consumer.domain', 'seecrits1').generate_launch_request('Instructor')
    headers |= {'Sec-Fetch-Site': 'cross-site', 'Origin': 'https://lms.example.com'}
    response = client.post(uri, headers=headers, data=body)
    assert response.status_code == 302
    assert _is_logged_in(client)


def test_lti_launch_without_trailing_slash(client: AppClient) -> None:
    """ An LMS may be configured with /lti; the launch must still be redirected to /lti/. """
    response = client.post('/lti', headers={'Sec-Fetch-Site': 'cross-site'})
    assert response.status_code == 308
    assert response.location.endswith('/lti/')
