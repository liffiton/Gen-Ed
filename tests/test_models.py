from sqlite3 import Row

import pytest
from flask import Flask

from gened.db import get_db
from gened.llm import DBMissingModelError, get_system_llm
from tests.conftest import AppClient


def _get_model_by_shortname(app: Flask, name: str) -> Row:
    with app.app_context():
        db = get_db()
        model: Row | None = db.execute("SELECT * FROM models WHERE shortname = ?", [name]).fetchone()
        assert model is not None
        return model

def test_model_creates(app: Flask, client: AppClient) -> None:
    client.login()
    response = client.post("models/create", data={
        'shortname': "own_llm",
        'custom_endpoint': 'own_endpoint',
        'model': "own_model",
    })
    assert response.status_code == 302 # successful redirect

    # verify model shows up in profile
    response = client.get("/profile/")
    assert 'own_llm' in response.text
    assert 'own_endpoint' in response.text
    assert 'own_model' in response.text

    # verify model shows up in class configuration screen (as option)
    client.get("/classes/switch/2")  # switch to class the current user created
    config_response = client.get("/instructor/config/")
    assert config_response.status_code == 200
    assert 'Custom own_llm' in config_response.text

    # verify edit response populates with model details
    model = _get_model_by_shortname(app, "own_llm")
    edit_response = client.get(f"models/edit/{model['id']}")
    assert edit_response.status_code == 200
    assert 'own_llm' in edit_response.text
    assert 'own_endpoint' in edit_response.text
    assert 'own_model' in edit_response.text

    # verify model does *not* show up in class configuration screen for another user
    client.logout()
    client.login('testadmin', 'testadminpassword')
    client.get("/classes/switch/5")  # switch to class the current user created
    config_response2 = client.get("/instructor/config/")
    assert config_response2.status_code == 200
    assert 'own_llm' not in config_response2.text

def test_model_handle_duplicate(client: AppClient) -> None:
    client.login()
    response = client.post("models/create", data={
        'shortname': 'Ollama',
        'custom_endpoint': 'ollama_endpoint',
        'model': 'meta',
    })
    assert response.status_code == 302
    response = client.get("/profile/")

    assert "Ollama" in response.text
    assert "Ollama (1)" not in response.text

    response = client.post("models/create", data={
        'shortname': 'Ollama',
        'custom_endpoint': 'ollama_endpoint',
        'model': 'meta',
    })
    assert response.status_code == 302
    response = client.get("/profile/")

    assert "Ollama" in response.text
    assert "Ollama (1)" in response.text

def test_model_name_shared_between_users(app: Flask, client: AppClient) -> None:
    """Different users can have models with the same name."""
    data = {'shortname': 'Shared', 'custom_endpoint': 'endpoint', 'model': 'model'}
    for username, password in [('testuser', 'testpassword'), ('testuser2', 'testuser2password')]:
        client.login(username, password)
        response = client.post("/models/create", data=data)
        assert response.status_code == 302
        client.logout()

    with app.app_context():
        rows = get_db().execute("SELECT shortname FROM models WHERE scope = 'user'").fetchall()
        assert [row['shortname'] for row in rows] == ['Shared', 'Shared']
        # Users' models must never be used as the system model.
        app.config['SYSTEM_MODEL_SHORTNAME'] = 'Shared'
        with pytest.raises(DBMissingModelError):
            get_system_llm()

def test_model_name_not_shared_with_system(app: Flask, client: AppClient) -> None:
    """A user's model cannot have the same name as a system model."""
    system_name = app.config['SYSTEM_MODEL_SHORTNAME']

    client.login('testuser', 'testpassword')
    response = client.post("/models/create", data={'shortname': system_name, 'custom_endpoint': 'endpoint', 'model': 'model'})
    assert response.status_code == 302

    with app.app_context():
        rows = get_db().execute("SELECT shortname FROM models WHERE scope = 'user'").fetchall()
        assert [row['shortname'] for row in rows] == [f'{system_name} (1)']

def test_class_can_keep_inactive_model(app: Flask, instructor: AppClient) -> None:
    """A class using a now-inactive model can save its settings, but not switch to another inactive model."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE models SET active = 0 WHERE id IN (1, 2)")
        db.commit()

    # the instructor fixture's class (id 2) uses model 1
    for model_id, api_key in [(1, 'new_key'), (2, 'rejected_key')]:
        instructor.post("/instructor/config/save/llm", data={
            'save_llm_form': '', 'model_id': model_id, 'llm_api_key': api_key,
        })

    with app.app_context():
        row = get_db().execute("SELECT model_id, llm_api_key FROM classes_user WHERE class_id = 2").fetchone()
        assert tuple(row) == (1, 'new_key')

def test_display_models_after_created_class(client: AppClient) -> None:
    client.login(username="testinstructor", password="testinstructorpassword")

    response = client.get("/profile/")
    assert "Additional Models" not in response.text
    assert "endpoint" not in response.text
    assert "Add custom model" not in response.text

    response = client.post("/classes/create/", data={
        'class_name': "Algorithms and Data Structures",
        'llm_api_key': 'none',
    })
    assert response.status_code == 302

    response = client.get("/profile/")
    assert "Additional Models" in response.text
    assert "model" in response.text
    assert "endpoint" in response.text
    assert "Add custom model" in response.text
