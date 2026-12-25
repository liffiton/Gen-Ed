# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import re

import pytest
from flask import Flask

from gened.db import get_db
from tests.conftest import AppClient


@pytest.mark.use_real_openai
def test_openai_exception(client: AppClient) -> None:
    """ Check that we raise the correct OpenAI exception if we have an invalid API key.
    NOTE that this is using base_app, and so openai is *not* monkey-patched.
    Requests go to the actual OpenAI endpoint.
    """
    client.login()

    response = client.post('/help/request', data={'code': 'code', 'error': 'error', 'issue': 'issue'})

    assert response.status_code == 302         # expect a redirect
    assert "/help/view/" in response.location  # to a query result view

    # follow the redirect to the query view
    response = client.get(response.location)
    # ensure error message is present in query view
    assert "notification is-danger" in response.text
    assert "Error (AuthenticationError)" in response.text
    assert "The API key set by the instructor for this class is invalid" in response.text


@pytest.mark.parametrize(('context_name'), ['default', 'default2', 'default3'])
def test_saved_context(client: AppClient, context_name: str) -> None:
    """ Check that previously-used context is auto-selected in help interface. """
    client.login()

    response = client.get('/classes/switch/2')  # switch to class 2 (where contexts are configured and this user has a role)
    assert response.status_code == 302

    response = client.get("/help/")
    assert "selected>" not in response.text  # no previously used context yet

    client.post('/help/request', data={'context': context_name, 'code': 'code', 'error': 'error', 'issue': 'issue'})

    response = client.get("/help/")
    assert f"selected>{context_name}<" in response.text


def test_context_description_shows_details_but_hides_avoid(client: AppClient) -> None:
    """The student-facing context description omits the instructor's avoid terms."""
    client.login()
    response = client.get('/classes/switch/2')
    assert response.status_code == 302

    response = client.get('/help/')
    assert response.status_code == 200
    assert 'Python2' in response.text
    assert 'details2' in response.text
    assert 'avoid2' not in response.text


def test_context_description_empty_for_whitespace_details(app: Flask, client: AppClient) -> None:
    """Whitespace-only details produce no student-facing description."""
    client.login()
    response = client.get('/classes/switch/2')
    assert response.status_code == 302

    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO config_items (class_id, item_type, name, class_order, available, config) VALUES (?, ?, ?, ?, ?, ?)",
            [2, 'context', 'blank_context', 3, '0001-01-01', '{"name":"blank_context","details":"   ","guidance":"","avoid":""}'],
        )
        db.commit()

    response = client.get('/help/')
    assert response.status_code == 200
    assert 'blank_context' in response.text
    assert re.search(r'"blank_context":\s*""', response.text)


def test_query_records_rendered_context(app: Flask, client: AppClient) -> None:
    """The context string stored with a query includes the full prompt text."""
    client.login()
    response = client.get('/classes/switch/2')
    assert response.status_code == 302

    response = client.post('/help/request', data={
        'context': 'default2',
        'code': 'code',
        'error': 'error',
        'issue': 'issue',
    })
    assert response.status_code == 302

    with app.app_context():
        row = get_db().execute(
            """
            SELECT cs.ctx_str
            FROM code_queries AS q
            JOIN context_strings AS cs ON cs.id = q.context_string_id
            WHERE q.user_id = ? AND q.context_name = ?
            ORDER BY q.id DESC
            LIMIT 1
            """,
            [11, 'default2'],
        ).fetchone()
    assert row is not None
    context_string = row['ctx_str']
    assert 'Python2' in context_string
    assert 'details2' in context_string
    assert 'avoid2' in context_string
    assert 'Environment and tools' in context_string
    assert 'Terms and concepts to avoid' in context_string


@pytest.mark.parametrize(('username', 'password'), [
    ('testuser', 'testpassword'),
    ('testadmin', 'testadminpassword'),
])
def test_query(client: AppClient, username: str, password: str) -> None:
    client.login(username, password)

    results = []

    for i in range(10):
        code = f"some very long test code to overflow the truncate limit in the query history and ensure this number is only in the main page: {i}"
        response = client.post(
            '/help/request',
            data={'code': code, 'error': 'test error', 'issue': 'test_issue'}
        )
        results.append((code, response.location))

    for code, path in results:
        response = client.get(path)
        assert code in response.text


@pytest.mark.parametrize("other_class_url", ['/classes/switch/3', '/classes/leave/'])
def test_query_other_class(client: AppClient, other_class_url: str) -> None:
    """A query from another of its owner's classes shows its class and a link to switch to it."""
    class_label = '<label class="label">Class:</label>'
    switch_url = '/classes/switch/2?next=/help/view/8'
    client.login('testuser', 'testpassword')
    client.get(other_class_url)

    response = client.get('/help/view/8')
    assert response.status_code == 200
    assert class_label in response.text
    assert switch_url in response.text

    response = client.get(switch_url, follow_redirects=True)
    assert 'response21' in response.text
    assert class_label not in response.text
    assert switch_url not in response.text


def test_recent_queries(client: AppClient) -> None:
    """Recent queries mark the one being viewed, and show the class only if it is not the current one."""
    client.login('testuser', 'testpassword')

    client.get('/classes/switch/2')
    text = client.get('/help/view/8').text
    assert 'Your recent queries:' in text
    assert 'issue22' in text
    assert 'Class: USER001' not in text
    assert text.count('aria-current="page"') == 1

    client.get('/classes/switch/3')
    text = client.get('/help/').text
    assert text.count('Class: USER001') == 2
    assert 'aria-current="page"' not in text
