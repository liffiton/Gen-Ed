# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import json
import re
from sqlite3 import Row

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


def test_update_context_saves_changes_to_db(app: Flask, instructor: AppClient) -> None:
    """Tests that updating a context correctly changes its data in the database."""
    # First, create a context to be updated
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Update Test Context',
    })
    context = _get_context_by_name(app, 'Update Test Context')
    context_id = context['id']

    response = instructor.post(f'/instructor/config/table/context/update/{context_id}', data={
        'name': 'Updated Context',
        'details': 'XYZ',
        'guidance': 'ABC',
        'avoid': '123',
        'document_filename[]': 'notes.docx',
        'document_text[]': 'Updated notes',
    }, content_type='multipart/form-data')
    assert response.status_code == 302  # Redirect after successful update

    with app.app_context():
        db = get_db()
        updated_context = db.execute("SELECT * FROM config_items WHERE item_type=? AND id = ?", (contexts_config_table.name, context_id)).fetchone()
        assert updated_context is not None
        assert updated_context['name'] == 'Updated Context'
        config = json.loads(updated_context['config'])
        assert config == {
            'name': 'Updated Context',
            'details': 'XYZ',
            'guidance': 'ABC',
            'avoid': '123',
            'documents': [{'filename': 'notes.docx', 'text': 'Updated notes'}],
        }


def test_update_context_can_remove_all_documents(app: Flask, instructor: AppClient) -> None:
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Context with document',
        'document_filename[]': 'notes.pdf',
        'document_text[]': 'Notes',
    }, content_type='multipart/form-data')
    context = _get_context_by_name(app, 'Context with document')

    response = instructor.post(f'/instructor/config/table/context/update/{context["id"]}', data={
        'name': 'Context with document',
    }, content_type='multipart/form-data')
    assert response.status_code == 302
    assert json.loads(_get_context_by_name(app, 'Context with document')['config'])['documents'] == []


def test_delete_context_removes_from_db(app: Flask, instructor: AppClient) -> None:
    """Tests that deleting a context removes it from the database."""
    # First, create a context to be deleted
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Delete Test Context',
    })
    context = _get_context_by_name(app, 'Delete Test Context')
    context_id = context['id']

    response = instructor.post(f'/instructor/config/table/context/delete/{context_id}')
    assert response.status_code == 302  # Redirect after successful deletion

    with app.app_context():
        db = get_db()
        deleted_context = db.execute("SELECT * FROM config_items WHERE item_type=? AND id = ?", (contexts_config_table.name, context_id)).fetchone()
        assert deleted_context is None


def test_cannot_update_context_from_another_class(app: Flask, instructor: AppClient) -> None:
    """Instructors cannot modify a context belonging to another class."""
    with app.app_context():
        before = get_db().execute("SELECT class_id, name, config FROM config_items WHERE id=1").fetchone()
    assert before is not None

    response = instructor.post('/instructor/config/table/context/update/1', data={'name': 'Hacked'})
    assert response.status_code == 403

    with app.app_context():
        after = get_db().execute("SELECT class_id, name, config FROM config_items WHERE id=1").fetchone()
    assert after is not None
    assert dict(after) == dict(before)


def test_cannot_delete_context_from_another_class(app: Flask, instructor: AppClient) -> None:
    """Instructors cannot delete a context belonging to another class."""
    response = instructor.post('/instructor/config/table/context/delete/1')
    assert response.status_code == 403

    with app.app_context():
        context = get_db().execute("SELECT class_id, name FROM config_items WHERE id=1").fetchone()
    assert context is not None
    assert context['class_id'] == 1
    assert context['name'] == 'default'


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
    """Tests that a non-instructor user is redirected from context management pages."""
    # Log in as a regular user (not an instructor)
    client.login(username='testuser2', password='testuser2password')

    response = client.get('/instructor/config/table/context/new')

    assert response.status_code == 403
    assert "Access denied." in response.text


def test_newly_created_contexts_appear_on_config_page(instructor: AppClient) -> None:
    """Tests that newly created contexts are listed on the main instructor config page."""
    # Load the config page initially
    response = instructor.get('/instructor/config/')

    # Check that default contexts are present and new ones are not
    assert response.status_code == 200
    assert 'default1' in response.text
    assert 'default2' in response.text
    assert 'default3' in response.text
    assert 'Context 1' not in response.text
    assert 'Context 2' not in response.text
    assert 'Context 3' not in response.text

    # Create a few new contexts
    instructor.post('/instructor/config/table/context/create', data={'name': 'Context 1'})
    instructor.post('/instructor/config/table/context/create', data={'name': 'Context 2'})
    instructor.post('/instructor/config/table/context/create', data={'name': 'Context 3'})

    # Reload the config page
    response = instructor.get('/instructor/config/')

    # Check that the new contexts are now displayed
    assert response.status_code == 200
    assert 'Context 1' in response.text
    assert 'Context 2' in response.text
    assert 'Context 3' in response.text


def test_context_edit_view(instructor: AppClient) -> None:
    """Tests that the edit view works and displays correct values."""
    # Load the config page initially
    response = instructor.get('/instructor/config/')

    # Check that default contexts are present
    assert response.status_code == 200
    assert 'default1' in response.text
    assert 'default2' in response.text
    assert 'default3' in response.text

    # Load the config page for default2
    response = instructor.get('/instructor/config/table/context/edit/6')
    assert response.status_code == 200
    assert 'Python2' in response.text
    assert 'details2' in response.text
    assert 'avoid2' in response.text
    assert re.search(r'<textarea\b[^>]*\bname="guidance"', response.text)
    assert 'Python1' not in response.text
    assert 'Python3' not in response.text
    assert 'avoid1' not in response.text
    assert 'avoid3' not in response.text


def test_context_edit_view_populates_hidden_instructions(app: Flask, instructor: AppClient) -> None:
    """The edit form repopulates details, general guidance, and avoid terms."""
    instructor.post('/instructor/config/table/context/create', data={
        'name': 'Edit Hidden',
        'details': 'Visible details',
        'guidance': 'Hidden guidance',
        'avoid': 'avoid-one\navoid-two',
        'document_filename[]': "Instructor's notes.pdf",
        'document_text[]': 'First line\n<example>',
    })
    context = _get_context_by_name(app, 'Edit Hidden')

    response = instructor.get(f'/instructor/config/table/context/edit/{context["id"]}')
    assert response.status_code == 200
    assert 'Visible details' in response.text
    assert 'Hidden guidance' in response.text
    assert 'avoid-one' in response.text
    assert 'avoid-two' in response.text
    assert r"Instructor\u0027s notes.pdf" in response.text
    assert r"First line\n\u003cexample\u003e" in response.text
    assert 'x-effect="setDocuments(contextDocuments)"' in response.text
