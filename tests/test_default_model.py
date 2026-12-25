import logging
import sqlite3
from pathlib import Path

import pytest
from flask import Flask

import codehelp
from gened import llm
from gened.base import DBMissingModelError
from gened.db import get_db
from gened.models import get_default_model_id
from tests.conftest import AppClient


def test_valid_default_model(app: Flask) -> None:
    """Test that a valid default model shortname works.

    Uses app fixture to be able to use its config and initialized database
    when creating a new app for the test.
    """
    instance_path = Path(app.instance_path)
    # Should work without raising any exceptions
    test_app = codehelp.create_app(
        test_config={
            'TESTING': True,
            'DATABASE': instance_path / 'test.db',
            'SYSTEM_MODEL_SHORTNAME': app.config['SYSTEM_MODEL_SHORTNAME'],
        },
        instance_path = instance_path
    )
    assert isinstance(test_app, Flask)


def test_invalid_model_shortname(app: Flask) -> None:
    """Test that an invalid model shortname raises an error.

    Uses app fixture to be able to use its initialized database
    when creating a new app for the test.
    """
    instance_path = Path(app.instance_path)
    with pytest.raises(DBMissingModelError):
        codehelp.create_app(
            test_config={
                'TESTING': True,
                'DATABASE': instance_path / 'test.db',
                'SYSTEM_MODEL_SHORTNAME': 'NONEXISTENT-MODEL',
            },
            instance_path = instance_path
        )


def test_pre_migration_model_lookup_only_warns(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An old model schema warns but does not prevent app startup."""
    def fail_lookup(*, by_shortname: str) -> None:  # noqa: ARG001 -- match get_model's signature
        raise sqlite3.OperationalError

    monkeypatch.setattr(llm, 'get_model', fail_lookup)
    with caplog.at_level(logging.WARNING):
        test_app = codehelp.create_app(
            test_config={
                'TESTING': True,
                'DATABASE': app.config['DATABASE'],
                'SYSTEM_MODEL_SHORTNAME': app.config['SYSTEM_MODEL_SHORTNAME'],
            },
            instance_path=Path(app.instance_path),
        )

    assert isinstance(test_app, Flask)
    assert any('You may need to run migrations.' in record.getMessage() for record in caplog.records)


def test_model_used_in_class_creation(app: Flask, client: AppClient) -> None:
    """Test that the default model is actually used when creating a new class."""
    # Login and create a class
    client.login()
    response = client.post(
        "/classes/create/",
        data={'class_name': 'Test Class', 'llm_api_key': 'test_key'}
    )
    assert response.status_code == 302

    # Check that the new class uses the default model
    with app.app_context():
        row = get_db().execute("SELECT model_id FROM classes_user ORDER BY class_id DESC LIMIT 1").fetchone()
        assert row['model_id'] == get_default_model_id()
