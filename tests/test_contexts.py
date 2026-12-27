# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import html
import json
import re
from sqlite3 import Row
from typing import Any

import pytest
from flask import Flask

from components.learning_contexts import contexts_config_table
from gened.db import get_db
from tests.conftest import AppClient


def _get_context_by_name(app: Flask, name: str) -> Row:
    with app.app_context():
        db = get_db()
        context: Row | None = db.execute("SELECT * FROM config_items WHERE item_type=? AND name = ?", [contexts_config_table.name, name]).fetchone()
        assert context is not None
        return context


def _get_all_items(app: Flask) -> dict[int, dict[str, Any]]:
    """Return every config item (in all classes), keyed by id."""
    with app.app_context():
        return {row['id']: dict(row) for row in get_db().execute("SELECT * FROM config_items")}


def test_create_context_saves_to_db(app: Flask, instructor: AppClient) -> None:
    """Tests that creating a context saves its name and config to the database."""
    response = instructor.post('/instructor/config/table/context/create', data={
        'name': 'Test Context',
        'details': 'XYZ',
        'guidance': 'ABC',
        'avoid': '123',
    })

    assert response.status_code == 302  # Redirect after successful creation
    context = _get_context_by_name(app, 'Test Context')
    config = json.loads(context['config'])
    assert config == {
        'name': 'Test Context',
        'details': 'XYZ',
        'guidance': 'ABC',
        'avoid': '123',
        'documents': [],
    }


def test_update_context_replaces_config(app: Flask, instructor: AppClient) -> None:
    """Tests that updating a context replaces its name and entire config, including documents."""
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Original',
        'details': 'Old details',
        'document_filename[]': 'old.pdf',
        'document_text[]': 'Old notes',
    })
    context_id = _get_context_by_name(app, 'Original')['id']

    response = instructor.post(f'/instructor/config/table/context/update/{context_id}', data={
        'name': 'Updated',
        'guidance': 'ABC',
        'avoid': '123',
        'document_filename[]': 'notes.docx',
        'document_text[]': 'Updated notes',
    })
    assert response.status_code == 302  # Redirect after successful update

    context = _get_context_by_name(app, 'Updated')
    assert context['id'] == context_id
    assert json.loads(context['config']) == {
        'name': 'Updated',
        'details': '',
        'guidance': 'ABC',
        'avoid': '123',
        'documents': [{'filename': 'notes.docx', 'text': 'Updated notes'}],
    }


def test_delete_context_removes_only_that_context(app: Flask, instructor: AppClient) -> None:
    expected = _get_all_items(app)
    del expected[6]  # 'default2' in the instructor's current class

    response = instructor.post('/instructor/config/table/context/delete/6')
    assert response.status_code == 302  # Redirect after successful deletion

    assert _get_all_items(app) == expected


@pytest.mark.parametrize(('method', 'action'), [
    ('GET', 'edit'),
    ('POST', 'copy'),
    ('POST', 'update'),
    ('POST', 'delete'),
])
def test_cannot_access_context_from_another_class(app: Flask, instructor: AppClient, method: str, action: str) -> None:
    """Instructors cannot view, copy, modify, or delete a context belonging to another class."""
    before = _get_all_items(app)
    assert before[1]['class_id'] == 1  # the instructor's current class is 2

    path = f'/instructor/config/table/context/{action}/1'
    response = instructor.get(path) if method == 'GET' else instructor.post(path, data={'name': 'Hacked'})
    assert response.status_code == 403

    assert _get_all_items(app) == before


@pytest.mark.parametrize('path', [
    '/instructor/config/table/context/new',
    '/instructor/config/table/context/edit/1',
])
def test_context_pages_require_login(client: AppClient, path: str) -> None:
    """Tests that context management pages redirect to login if the user is not authenticated."""
    response = client.get(path)

    assert response.status_code == 302
    assert response.headers['Location'].startswith('/auth/login')


def test_context_pages_require_instructor_role(client: AppClient) -> None:
    """Tests that a non-instructor user cannot access context management pages."""
    # Log in as a regular user (not an instructor)
    client.login(username='testuser2', password='testuser2password')

    response = client.get('/instructor/config/table/context/new')

    assert response.status_code == 403
    assert "Access denied." in response.text


def test_edit_form_populates_all_fields(app: Flask, instructor: AppClient) -> None:
    """The edit form is filled with the saved values, with special characters intact.

    Any value missing or garbled here would be lost or corrupted on the next save.
    """
    fields = {
        'details': 'Visible <b>details</b>',
        'guidance': "Don't say </textarea>",
        'avoid': 'avoid-one\navoid-two',
    }
    document = {'filename': "Instructor's notes.pdf", 'text': 'First line\n<example> "quoted" & \'single\''}
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Edit "Me"',
        **fields,
        'document_filename[]': document['filename'],
        'document_text[]': document['text'],
    })
    context_id = _get_context_by_name(app, 'Edit "Me"')['id']

    response = instructor.get(f'/instructor/config/table/context/edit/{context_id}')
    assert response.status_code == 200

    name_match = re.search(r'<input\b[^>]*\bname="name"[^>]*\bvalue="([^"]*)"', response.text)
    assert name_match is not None
    assert html.unescape(name_match[1]) == 'Edit "Me"'

    for field, value in fields.items():
        match = re.search(rf'<textarea\b[^>]*\bname="{field}"[^>]*>(.*?)</textarea>', response.text, re.DOTALL)
        assert match is not None
        assert html.unescape(match[1]) == value

    # Documents are in a single-quoted attribute, so an unescaped quote would end it early.
    data_match = re.search(r"x-data='\{ contextDocuments: \[\s*([^']*?),\s*\] \}'", response.text)
    assert data_match is not None
    assert json.loads(html.unescape(data_match[1])) == document
