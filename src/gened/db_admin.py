# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import errno
import secrets
import sqlite3
import string
from collections.abc import Callable
from getpass import getpass
from importlib import resources
from pathlib import Path

import click
import pyrage
from flask import current_app
from flask.app import Flask
from werkzeug.security import generate_password_hash

from .component_registry import get_registered_components
from .db import get_db

AUTH_PROVIDER_LOCAL = 1
MIN_PASSWORD_LENGTH = 3


def encrypt_file(source: Path, target: Path) -> None:
    """Encrypt a file using the configured public key"""
    pubkey = current_app.config['AGE_PUBLIC_KEY']
    recipient: pyrage.ssh.Recipient | pyrage.x25519.Recipient
    if pubkey.startswith('ssh'):
        recipient = pyrage.ssh.Recipient.from_str(pubkey)
    else:
        recipient = pyrage.x25519.Recipient.from_str(pubkey)
    pyrage.encrypt_file(str(source), str(target), [recipient])


def backup_db(target: Path) -> None:
    """ Safely make a backup of the database to the given path.
    If AGE_PUBLIC_KEY is set, the backup will be encrypted using that key.
    target: Path object to the location of the new backup. Must not exist yet or be empty.
    """
    if target.exists() and target.stat().st_size > 0:
        raise FileExistsError(errno.EEXIST, "File already exists and is not empty", target)

    encryption_key = current_app.config.get('AGE_PUBLIC_KEY')
    if not encryption_key:
        current_app.logger.warning("Creating database backup *without* encryption - no AGE_PUBLIC_KEY configured.")

    db = get_db()

    # Create unencrypted backup (either final or temporary)
    db_output = target
    if encryption_key:
        db_output = db_output.with_suffix('.tmp')
    try:
        tmp_db = sqlite3.connect(db_output)
        try:
            with tmp_db:
                db.backup(tmp_db)
        finally:
            tmp_db.close()

        if encryption_key:
            encrypt_file(db_output, target)
    finally:
        if encryption_key:
            # Never leave the unencrypted temp file behind, even if the backup fails
            db_output.unlink(missing_ok=True)


# Functions to be called at the end of init_db().
_on_init_db_callbacks: list[Callable[[], None]] = []


def on_init_db(func: Callable[[], None]) -> Callable[[], None]:
    """Decorator to mark a function as a callback to be called at the end of init_db()."""
    _on_init_db_callbacks.append(func)
    return func


class DatabaseExistsError(Exception):
    def __init__(self, path: str | Path) -> None:
        super().__init__(f"Database file {path} already exists. Delete it before initializing or use migrations to update.")

def init_db() -> None:
    """Create new database (fails if the file already exists)."""
    if Path(current_app.config['DATABASE']).exists():
        raise DatabaseExistsError(current_app.config['DATABASE'])

    db = get_db()

    # Common schema in the gened package + registered component schemas
    schema_resources = [
        ('gened', 'schema_common.sql'),
    ]
    # add component schemas
    schema_resources.extend(
        (c.package, c.schema_file) for c in get_registered_components() if c.schema_file
    )
    # importlib.resources: https://stackoverflow.com/a/73497763/
    # requires Python 3.9+
    for package_name, schema_file in schema_resources:
        schema_res = resources.files(package_name).joinpath(schema_file)
        with resources.as_file(schema_res) as file_path, file_path.open(encoding="utf-8") as f:
            db.executescript(f.read())

    # App-specific schema in the app's package (if it exists)
    try:
        with current_app.open_resource('schema.sql', mode='r', encoding='utf-8') as f:
            db.executescript(f.read())
    except FileNotFoundError:
        # No app-specific schema file, which is fine
        pass

    rebuild_views()

    # Mark all existing migrations as applied (since this is a fresh DB)
    for func in _on_init_db_callbacks:
        func()

    db.commit()


def drop_views() -> None:
    """ Remove all views created in rebuild_views to provide a clean slate for migrations. """
    db = get_db()
    db.execute("DROP VIEW IF EXISTS v_user_items")
    db.execute("DROP VIEW IF EXISTS v_user_activity")
    db.commit()


def _user_activity_view_sql(activity_sources: list[tuple[str, str]]) -> str:
    """Build the SQL for ``v_user_activity``, with one row per eligible user.

    The CTE calculates each user's account creation time, latest activity across
    component tables, latest role creation time, latest class creation time, and
    latest activity by anyone in a class the user created or actively instructs.
    The outer SELECT takes the latest of those five timestamps.  The CTE is
    MATERIALIZED because SQLite would otherwise re-run its subqueries for every
    reference to their columns.

    ``activity_sources`` contains the registered component tables and their
    timestamp columns. Their timestamps are combined with ``UNION ALL`` and
    ``MAX``; if there are no such sources, ``last_query_time`` and
    ``last_class_activity_time`` are ``NULL``.
    """
    if activity_sources:
        unions = " UNION ALL ".join(
            f"SELECT {time_col} AS t FROM {table_name} WHERE user_id = users.id"  # noqa: S608
            for table_name, time_col in activity_sources
        )  # table and column names come from statically registered components
        last_query_time = f"(SELECT MAX(t) FROM ({unions}))"  # noqa: S608

        # Start from the roles in each class, and look up their activity by role_id.
        # CROSS JOIN makes SQLite keep that order; otherwise, it may choose to scan
        # an entire activity table for every user.
        class_ids = """
            SELECT class_id FROM classes_user WHERE creator_user_id = users.id
            UNION
            SELECT class_id FROM roles WHERE user_id = users.id AND role = 'instructor' AND active
        """
        class_unions = " UNION ALL ".join(
            f"""
            SELECT activity.{time_col} AS t
            FROM roles AS class_roles
            CROSS JOIN {table_name} AS activity ON activity.role_id = class_roles.id
            WHERE class_roles.class_id IN ({class_ids})
            """  # noqa: S608
            for table_name, time_col in activity_sources
        )
        last_class_activity_time = f"(SELECT MAX(t) FROM ({class_unions}))"  # noqa: S608
    else:
        last_query_time = "NULL"
        last_class_activity_time = "NULL"

    return f"""
        CREATE VIEW v_user_activity AS
        WITH activity_by_user AS MATERIALIZED (
            SELECT
                users.id,
                users.display_name,
                users.display_extra,
                auth_providers.name AS auth_provider,
                users.delete_status,
                -- Cast to TEXT so PARSE_DECLTYPES leaves this timestamp as a string.
                CAST(users.created AS TEXT) AS created,
                {last_query_time} AS last_query_time,
                (SELECT MAX(roles.created) FROM roles WHERE roles.user_id=users.id) AS last_role_created_time,
                (SELECT MAX(classes_user.created) FROM classes_user WHERE classes_user.creator_user_id=users.id) AS last_class_created_time,
                {last_class_activity_time} AS last_class_activity_time
            FROM users
            LEFT JOIN auth_providers ON auth_providers.id=users.auth_provider
            WHERE
                NOT users.is_admin
                AND users.id != -1
                AND users.delete_status != 'deleted'
        )
        SELECT
            *,
            -- Timestamps are text, so '' sorts before any timestamp and represents missing values.
            MAX(
                IFNULL(created, ''),
                IFNULL(last_query_time, ''),
                IFNULL(last_role_created_time, ''),
                IFNULL(last_class_created_time, ''),
                IFNULL(last_class_activity_time, '')
            ) AS last_activity
        FROM activity_by_user
    """  # noqa: S608 -- table and column names come from statically registered components


def rebuild_views() -> None:
    """ Populate the database with views built for/from registered components. """
    db = get_db()

    components = get_registered_components()
    # (table, time column) for each component that records activity times
    activity_sources = [
        (ds.table_name, ds.time_col)
        for ds in (component.data_source for component in components)
        if ds is not None and ds.time_col is not None
    ]
    union_parts = []
    for table_name, time_col in activity_sources:
        union_parts.append(f"""
            SELECT
                '{table_name}' AS component,
                t.user_id AS user_id,
                t.role_id AS role_id,
                r.class_id AS class_id,  -- including this allows some queries to get more efficient query plans
                t.{time_col} AS entry_time
            FROM {table_name} t
            LEFT JOIN roles r ON r.id=t.role_id
        """)  # noqa: S608 -- table and column names come from statically registered components

    db.execute("DROP VIEW IF EXISTS v_user_items")
    db.execute(f"""
        CREATE VIEW v_user_items AS
        {' UNION ALL '.join(union_parts)}
    """)
    # validate view immediately
    try:
        db.execute("SELECT 1 FROM v_user_items")
    except sqlite3.OperationalError:
        db.execute("DROP VIEW IF EXISTS v_user_items")
        raise

    db.execute("DROP VIEW IF EXISTS v_user_activity")
    db.execute(_user_activity_view_sql(activity_sources))
    # validate view immediately
    try:
        db.execute("SELECT 1 FROM v_user_activity")
    except sqlite3.OperationalError:
        db.execute("DROP VIEW IF EXISTS v_user_activity")
        raise

    db.commit()


@click.command('initdb')
def init_db_command() -> None:
    """Create new database (fails if the file already exists)."""
    try:
        init_db()
    except DatabaseExistsError as e:
        click.secho(f"Error: {e}", fg='red', bold=True)
        raise click.Abort from e
    else:
        click.echo('Initialized the database.')


@click.command('newuser')
@click.argument('username')
@click.option('--admin', is_flag=True, help="Make the new user an admin.")
@click.option('--tester', is_flag=True, help="Make the new user a tester.")
def newuser_command(username: str, *, admin: bool = False, tester: bool = False) -> None:
    """Add a new user to the database.  Generates and prints a random password."""
    db = get_db()

    # Check for pre-existing username
    existing = db.execute("SELECT username FROM auth_local WHERE username=?", [username]).fetchone()
    if existing:
        click.secho(f"Error: username {username} already exists.", fg='red')
        raise click.Abort

    new_password = ''.join(secrets.choice(string.ascii_letters) for _ in range(12))
    cur = db.execute("INSERT INTO users(auth_provider, auth_name, is_admin, is_tester, query_tokens) VALUES(?, ?, ?, ?, 0)",
                     [AUTH_PROVIDER_LOCAL, username, admin, tester])
    db.execute("INSERT INTO auth_local(user_id, username, password) VALUES(?, ?, ?)",
               [cur.lastrowid, username, generate_password_hash(new_password)])
    db.commit()

    click.secho("User added to the database:", fg='green')
    click.echo(f"  username: {username}\n  password: {new_password}")


@click.command('setpassword')
@click.argument('username')
def setpassword_command(username: str) -> None:
    """Set the password for an existing user.  Requests the password interactively."""
    db = get_db()

    # Check for pre-existing username
    existing = db.execute("SELECT username FROM auth_local WHERE username=?", [username]).fetchone()
    if not existing:
        click.secho(f"Error: username {username} does not exist as a local user.", fg='red')
        raise click.Abort

    password1 = getpass("New password: ")
    if len(password1) < MIN_PASSWORD_LENGTH:
        click.secho(f"Error: password must be at least {MIN_PASSWORD_LENGTH} characters long.", fg='red')
        raise click.Abort

    password2 = getpass("      Repeat: ")
    if password1 != password2:
        click.secho("Error: passwords do not match.", fg='red')
        raise click.Abort

    db.execute("UPDATE auth_local SET password=? WHERE username=?", [generate_password_hash(password1), username])
    db.commit()

    click.secho(f"Password updated for user {username}.", fg='green')


def init_app(app: Flask) -> None:
    app.cli.add_command(init_db_command)
    app.cli.add_command(newuser_command)
    app.cli.add_command(setpassword_command)
