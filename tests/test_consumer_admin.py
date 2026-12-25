# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from flask import Flask

from gened.db import get_db
from tests.conftest import AppClient


def test_create_consumer(client: AppClient) -> None:
    client.login('testadmin', 'testadminpassword')
    response = client.post(
        '/admin/consumer/update',
        data={
            'lti_consumer': 'test_consumer',
            'lti_secret': 'test_secret',
            'llm_api_key': 'test_llm_api_key',
            'model_id': 1
        },
        follow_redirects=True
    )
    assert response.status_code == 200
    assert b"Consumer test_consumer created." in response.data
    assert len(response.history) == 1  # one redirect
    assert response.request.path == '/admin/consumer/3'
    assert b"test_secret" in response.data


def test_edit_consumer(client: AppClient) -> None:
    client.login('testadmin', 'testadminpassword')
    response = client.post(
        '/admin/consumer/update',
        data={
            'consumer_id': 1,
            'lti_secret': 'new_secret',
            'llm_api_key': 'new_llm_api_key',
            'model_id': 2
        },
        follow_redirects=True
    )
    assert response.status_code == 200
    assert len(response.history) == 1  # one redirect
    assert response.request.path == '/admin/consumer/1'
    assert b"Consumer updated." in response.data
    assert b"new_secret" in response.data


def test_consumer_form_includes_inactive_model(app: Flask, client: AppClient) -> None:
    """A consumer's current model is still selected in its form after being deactivated."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE models SET active = 0 WHERE id = 1")
        db.commit()

    client.login('testadmin', 'testadminpassword')
    response = client.get('/admin/consumer/1')  # uses model 1
    assert '<option value="1" selected>' in response.text


def test_delete_consumer_with_dependencies(client: AppClient) -> None:
    client.login('testadmin', 'testadminpassword')
    response = client.post(
        '/admin/consumer/delete/1',
        follow_redirects=True
    )
    assert response.status_code == 200
    assert len(response.history) == 1  # one redirect
    assert response.request.path == '/admin/consumer/1'
    assert b"Cannot delete consumer: there are related classes." in response.data


def test_delete_consumer_with_no_classes(client: AppClient) -> None:
    client.login('testadmin', 'testadminpassword')
    response = client.post(
        '/admin/consumer/delete/2',
        follow_redirects=True
    )
    assert response.status_code == 200
    assert len(response.history) == 1  # one redirect
    assert response.request.path == '/admin/'
    assert "Consumer 'consumer.otherdomain' deleted." in response.text
    assert response.text.count("consumer.otherdomain") == 1  # only in the message, not in the table


def test_delete_consumer_invalid(client: AppClient) -> None:
    client.login('testadmin', 'testadminpassword')
    response = client.post(
        '/admin/consumer/delete/3',
        follow_redirects=True
    )
    assert response.status_code == 200
    assert len(response.history) == 1  # one redirect
    assert response.request.path == '/admin/consumer/3'
    assert b"Invalid id." in response.data
    assert b"deleted." not in response.data
