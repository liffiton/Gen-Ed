# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests of the migration runner, using throwaway migration scripts.

Tests of specific migrations are only useful until those migrations have been
applied everywhere, so they do not need to be kept here permanently.
"""

import sqlite3
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from flask import Flask
from flask.cli import FlaskGroup

import codehelp
from gened import db_admin
from gened.component_registry import register_component
from gened.components import GenEdComponent
from gened.db import get_db

TEST_PACKAGE = 'migration_test_component'


@pytest.fixture
def migrations_dir(app: Flask, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The (empty) migrations directory of a temporary component registered in the app."""
    path = tmp_path / TEST_PACKAGE / 'migrations'
    path.mkdir(parents=True)
    (path.parent / '__init__.py').touch()
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.delitem(sys.modules, TEST_PACKAGE, raising=False)  # may be cached from an earlier test

    with app.app_context():
        register_component(GenEdComponent(
            package=TEST_PACKAGE,
            name=TEST_PACKAGE,
            display_name='Migration test',
            description='Provides migrations for testing.',
            migrations_dir='migrations',
        ))
    return path


def _migrate(app: Flask) -> Result:
    with app.app_context():
        return app.test_cli_runner().invoke(args=['migrate', '--auto'])


def _migration_status(app: Flask) -> dict[str, bool]:
    """Map the filename of each recorded test migration to whether it succeeded."""
    with app.app_context():
        rows = get_db().execute("SELECT filename, succeeded FROM migrations WHERE filename LIKE '%--runner-test-%'")
        return {row['filename']: bool(row['succeeded']) for row in rows}


def test_migrate_applies_pending_in_order(app: Flask, migrations_dir: Path) -> None:
    """Pending migrations run once each, in filename order, after a backup is made."""
    first, second = '29990101--runner-test-create.sql', '29990102--runner-test-insert.sql'
    # Written in reverse order; the second fails unless the first has already run.
    (migrations_dir / second).write_text("INSERT INTO runner_test (val) VALUES ('migrated');")
    (migrations_dir / first).write_text("CREATE TABLE runner_test (val TEXT);")

    result = _migrate(app)
    assert result.exit_code == 0, result.output
    assert _migration_status(app) == {first: True, second: True}

    # The backup holds the database as it was before the migrations.
    backups = list((Path(app.instance_path) / 'backups').iterdir())
    assert len(backups) == 1
    backup = sqlite3.connect(backups[0])
    try:
        tables = {name for (name,) in backup.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        backup.close()
    assert 'users' in tables
    assert 'runner_test' not in tables

    # Applied migrations are not run again.
    result = _migrate(app)
    assert result.exit_code == 0, result.output

    with app.app_context():
        db = get_db()
        assert [row['val'] for row in db.execute("SELECT val FROM runner_test")] == ['migrated']
        # Views are dropped for each migration and must be rebuilt afterward.
        db.execute("SELECT 1 FROM v_user_items")
        db.execute("SELECT 1 FROM v_user_activity")


def test_migrate_stops_at_failure(app: Flask, migrations_dir: Path) -> None:
    """A failed migration is recorded as failed, and later migrations are not run."""
    good, bad, later = (
        '29990101--runner-test-good.sql', '29990102--runner-test-bad.sql', '29990103--runner-test-later.sql'
    )
    (migrations_dir / good).write_text("CREATE TABLE runner_test_good (val TEXT);")
    (migrations_dir / bad).write_text("INSERT INTO no_such_table VALUES (1);")
    (migrations_dir / later).write_text("CREATE TABLE runner_test_later (val TEXT);")

    result = _migrate(app)
    assert result.exit_code != 0
    assert 'no_such_table' in result.output
    assert _migration_status(app) == {good: True, bad: False}

    with app.app_context():
        tables = {
            row['name'] for row in get_db().execute("SELECT name FROM sqlite_master WHERE name LIKE 'runner_test_%'")
        }
    assert tables == {'runner_test_good'}


def test_migrate_skips_startup_db_setup(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    """Loading the app for `flask migrate` does not touch existing views."""
    def fail_if_rebuilding() -> None:
        pytest.fail('Rebuilt views during app startup for migrate')

    monkeypatch.setattr(db_admin, 'rebuild_views', fail_if_rebuilding)
    monkeypatch.setenv('FLASK_RUN_FROM_CLI', 'true')  # restore Flask's env change after the test
    args = ['migrate', '--help']
    monkeypatch.setattr(sys, 'argv', ['flask', *args])
    group = FlaskGroup(
        create_app=lambda: codehelp.create_app(
            test_config={'TESTING': True, 'DATABASE': app.config['DATABASE']},
            instance_path=Path(app.instance_path),
        ),
        load_dotenv=False,
    )

    result = CliRunner().invoke(group, args)
    assert result.exit_code == 0, result.exception
    assert '--auto' in result.output
