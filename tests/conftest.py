# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import shutil
import tempfile
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openai
import pytest
from dotenv import find_dotenv, load_dotenv
from flask import Flask
from flask.testing import FlaskClient, FlaskCliRunner
from jinja2 import FileSystemBytecodeCache
from werkzeug.routing import Rule
from werkzeug.test import TestResponse

import codehelp
from gened.auth import get_auth
from gened.base import GenEdAppBuilder
from gened.db import get_db
from gened.db_admin import init_db
from gened.testing.mocks import mock_async_completion, mock_completion

# Load test DB data
test_sql = Path(__file__).parent / 'test_data.sql'
with test_sql.open('rb') as f:
    _test_data_sql = f.read().decode('utf8')

TEST_DB_NAME = 'test.db'


@pytest.fixture(scope='session', autouse=True)
def _load_env() -> None:
    env_file = find_dotenv('.env.test')
    # Override any values set in the developer's shell, so they can't affect tests.
    load_dotenv(env_file, override=True)


# The fixtures below speed up the test suite.  Each test still gets its own
# newly created app and its own database file; only the results of expensive,
# repeated computations are shared between tests.

@pytest.fixture(scope='session', autouse=True)
def _cache_url_rule_builders() -> Generator[None]:
    """ Reuse Werkzeug's generated URL-building functions across app instances.

    Werkzeug generates and compiles two Python functions for every URL rule,
    which otherwise dominates the time taken by create_app().  The functions
    receive the rule as an argument, so they are safe to share between rules
    that would generate the same code.

    This wraps a private Werkzeug method.  If a Werkzeug update breaks it, this
    fixture can be deleted; it only affects speed.
    """
    compile_builder = Rule._compile_builder  # noqa: SLF001 -- no public equivalent
    cache: dict[tuple[Any, ...], Callable[..., tuple[str, str]]] = {}

    def cached_compile_builder(self: Rule, append_unknown: bool) -> Callable[..., tuple[str, str]]:
        # default values are also compiled into the code
        key = (self.rule, tuple(self._trace), repr(self.defaults), append_unknown)
        if key not in cache:
            cache[key] = compile_builder(self, append_unknown)
        return cache[key]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Rule, '_compile_builder', cached_compile_builder)
        yield


@pytest.fixture(scope='session')
def _template_cache(tmp_path_factory: pytest.TempPathFactory) -> FileSystemBytecodeCache:
    """ A cache of compiled Jinja templates, shared by all apps in this process. """
    return FileSystemBytecodeCache(str(tmp_path_factory.mktemp('jinja_cache')))


def create_test_app(instance_path: Path) -> Flask:
    """ Create an app with the standard test config, using the database (if any) in instance_path. """
    return codehelp.create_app(
        test_config={
            'TESTING': True,
            'DATABASE': str(instance_path / TEST_DB_NAME),
            'SYSTEM_API_KEY': 'invalid',  # ensure an invalid API key for testing
            'AGE_PUBLIC_KEY': None,  # ignore any key in the environment or .env, so backups are not encrypted
        },
        instance_path=instance_path,
    )


def make_test_builder(instance_path: Path) -> GenEdAppBuilder:
    """ Create a builder for a minimal app with no components registered. """
    # 'components' is only used as an import name with no schema or migrations of its own
    return GenEdAppBuilder(
        'components',
        {'TESTING': True, 'APPLICATION_TITLE': 'Test', 'DATABASE_NAME': TEST_DB_NAME, 'DOCS_DIR': instance_path},
        instance_path,
    )


@pytest.fixture(scope='session')
def _template_db(_load_env: None, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """ Build a database with the test data once, to be copied for each test. """
    app = create_test_app(tmp_path_factory.mktemp('template_db'))
    with app.app_context():
        init_db()
        get_db().executescript(_test_data_sql)
    # The only connection is now closed, so SQLite has merged the WAL into the main file.
    db_path = Path(app.config['DATABASE'])
    assert not db_path.with_name(f'{db_path.name}-wal').exists()
    return db_path


@pytest.fixture
def app(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    _template_db: Path,
    _template_cache: FileSystemBytecodeCache,
) -> Generator[Flask]:
    """ Provides an application object and by default monkey patches openai to
    *not* send requests: the most common case for testing.

    If used in a test decorated with @pyest.mark.use_real_openai, then it will
    *not* patch openai, and requests in that test will go to the real OpenAI
    endpoint.
    """
    if "use_real_openai" not in request.keywords:  # the default is that the marker is *not* used
        # Mock OpenAI completions to not hit OpenAI's API  (0 delay for testing)
        monkeypatch.setattr(openai.resources.chat.Completions, "create", mock_completion(0.0))
        monkeypatch.setattr(openai.resources.chat.AsyncCompletions, "create", mock_async_completion(0.0))

    # Create a temporary app root with instance directory
    with tempfile.TemporaryDirectory() as temp_dir:
        instance_path = Path(temp_dir)

        shutil.copyfile(_template_db, instance_path / TEST_DB_NAME)
        app = create_test_app(instance_path)
        app.jinja_env.bytecode_cache = _template_cache

        yield app
        # Directory cleanup happens automatically when the context manager exits


@pytest.fixture
def runner(app: Flask) -> FlaskCliRunner:
    return app.test_cli_runner()


class AppClient(FlaskClient):
    """ A wrapper around FlaskClient to add some app-specific helper functions. """
    def __init__(self, base_client: FlaskClient):
        # store the underlying FlaskClient
        self._base = base_client

    def __getattr__(self, name: str) -> Any:
        """ Pass properties and methods through to the base FlaskClient. """
        return getattr(self._base, name)

    def login(self, username: str='testuser', password: str='testpassword', next_url: str | None = None) -> TestResponse:
        return self.post(
            '/auth/local_login',
            data={'username': username, 'password': password, 'next': next_url}
        )

    def logout(self) -> TestResponse:
        return self.post('/auth/logout')


@pytest.fixture
def client(app: Flask) -> AppClient:
    return AppClient(app.test_client())


@pytest.fixture
def instructor(client: AppClient) -> AppClient:
    with client:
        client.login('testuser', 'testpassword')    # log in as a user that has an instructor role in a class
        response = client.get('/classes/switch/2')  # switch to a class in which this user is an instructor
        assert response.status_code == 302
        auth = get_auth()
        assert auth.cur_class is not None
        assert auth.cur_class.class_id == 2

    return client


TEST_OAUTH_USER = {
    'email': 'test@example.com',
    'name': 'Test OAuth User',
    'sub': '12345',  # OpenID Connect ID
    'id': '54321',   # Github ID
}

@pytest.fixture
def mock_oauth_client() -> MagicMock:
    """Create a mock OAuth client that can be configured per-test"""
    mock_oauth_client = MagicMock()
    mock_oauth_client.test_user = TEST_OAUTH_USER
    mock_oauth_client.authorize_access_token.return_value = {
        'userinfo': TEST_OAUTH_USER.copy(),  # tests may modify this
    }
    return mock_oauth_client

@pytest.fixture
def mock_oauth_patch(mock_oauth_client: MagicMock) -> Generator[MagicMock]:
    # Patch OAuth client creation to return our mock
    with patch('gened.oauth._oauth.create_client', return_value=mock_oauth_client):
        yield mock_oauth_client
