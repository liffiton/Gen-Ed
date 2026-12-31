import html
import io
import json
import re
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
import requests
import requests.adapters
from flask import Flask, url_for
from joserfc import jwt
from joserfc.jwk import RSAKey
from werkzeug.test import TestResponse

from gened.auth import get_auth
from gened.db import get_db
from gened.oauth import GOOGLE_CONF_URL, MICROSOFT_CONF_URL
from tests.conftest import AppClient

GOOGLE_URL = "https://accounts.google.com"
MICROSOFT_URL = "https://login.microsoftonline.com/common"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_URL = "https://api.github.com"

SIGNING_KEY = RSAKey.generate_key(2048, parameters={'kid': 'test-key'})


class FakeProviders:
    """Stands in for the OAuth providers' servers, so tests can run full logins using the real OAuth client."""

    def __init__(self) -> None:
        self.requested_urls: list[str] = []
        self.responses: dict[str, Any] = {
            GOOGLE_CONF_URL: {
                'issuer': GOOGLE_URL,
                'authorization_endpoint': f"{GOOGLE_URL}/o/oauth2/v2/auth",
                'token_endpoint': f"{GOOGLE_URL}/token",
                'jwks_uri': f"{GOOGLE_URL}/certs",
                'id_token_signing_alg_values_supported': ['RS256'],
            },
            f"{GOOGLE_URL}/certs": {'keys': [SIGNING_KEY.as_dict(private=False)]},
            MICROSOFT_CONF_URL: {
                'issuer': "https://login.microsoftonline.com/{tenantid}/v2.0",  # literal, as served by Microsoft
                'authorization_endpoint': f"{MICROSOFT_URL}/oauth2/v2.0/authorize",
                'token_endpoint': f"{MICROSOFT_URL}/oauth2/v2.0/token",
                'jwks_uri': f"{MICROSOFT_URL}/discovery/v2.0/keys",
                'id_token_signing_alg_values_supported': ['RS256'],
            },
            f"{MICROSOFT_URL}/discovery/v2.0/keys": {'keys': [SIGNING_KEY.as_dict(private=False)]},
            # GitHub uses plain OAuth 2: no config or ID token, and user info comes from its API
            GITHUB_TOKEN_URL: {'access_token': 'test-token', 'token_type': 'bearer', 'scope': 'user:email'},
            f"{GITHUB_API_URL}/user": {'id': 54321, 'login': 'octotest', 'name': 'GitHub User', 'email': None},
            f"{GITHUB_API_URL}/user/emails": [
                {'email': 'other@example.com', 'primary': False},
                {'email': 'github_test@example.com', 'primary': True},
            ],
        }

    def send(self, request: requests.PreparedRequest) -> requests.Response:
        assert request.url
        self.requested_urls.append(request.url)
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response.request = request
        response.headers['Content-Type'] = 'application/json'
        response.raw = io.BytesIO(json.dumps(self.responses[request.url]).encode())
        return response


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> FakeProviders:
    fake = FakeProviders()
    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', lambda _self, request, **_kwargs: fake.send(request))
    return fake


def redirect_params(response: TestResponse) -> dict[str, str]:
    """Get the query parameters from a redirect response's URL."""
    return dict(parse_qsl(urlsplit(response.location).query))


def start_login(client: AppClient, provider: str, **login_args: Any) -> dict[str, str]:
    """Start a login and return the parameters sent to the provider in the redirect."""
    response = client.get(f'/oauth/login/{provider}', query_string=login_args)
    assert response.status_code == 302
    return redirect_params(response)


def finish_login(
    client: AppClient,
    providers: FakeProviders,
    provider: str,
    auth_params: dict[str, str],
    claims: dict[str, Any] | None = None,
) -> TestResponse:
    """Finish a login begun with start_login() at an OpenID Connect provider, optionally overriding some ID token
    claims, and return the callback's response."""
    conf_url = {'google': GOOGLE_CONF_URL, 'microsoft': MICROSOFT_CONF_URL}[provider]
    token_url = providers.responses[conf_url]['token_endpoint']
    now = int(time.time())
    all_claims = {
        'iss': GOOGLE_URL,  # Microsoft's depends on the tenant, so its tests must override this
        'aud': auth_params['client_id'],
        'sub': '12345',
        'email': f'{provider}_test@example.com',
        'name': f'{provider.capitalize()} User',
        'nonce': auth_params['nonce'],
        'iat': now,
        'exp': now + 600,
    } | (claims or {})
    providers.responses[token_url] = {
        'access_token': 'test-token',
        'token_type': 'Bearer',
        'id_token': jwt.encode({'alg': 'RS256', 'kid': 'test-key'}, all_claims, SIGNING_KEY),
    }
    return client.get(f'/oauth/auth/{provider}', query_string={'code': 'test-code', 'state': auth_params['state']})


def google_login(
    client: AppClient, providers: FakeProviders, claims: dict[str, Any] | None = None, **login_args: Any
) -> TestResponse:
    """Run a full Google login, optionally overriding some ID token claims, and return the callback's response."""
    return finish_login(client, providers, 'google', start_login(client, 'google', **login_args), claims)


def assert_login_rejected(response: TestResponse) -> None:
    """Check a callback's response for a rejected login.  Must be called with the client's context active."""
    assert response.status_code == 302
    assert response.location == url_for('auth.login')
    assert get_auth().user is None


@pytest.mark.parametrize("route", ['login', 'auth'])
@pytest.mark.parametrize("provider", ['fake_provider', 'lti'])  # lti is a valid external provider, but not for OAuth
def test_invalid_provider(client: AppClient, route: str, provider: str) -> None:
    """Test requests for a provider that does not exist or does not use OAuth"""
    response = client.get(f'/oauth/{route}/{provider}')
    assert response.status_code == 404

@pytest.mark.parametrize(("provider", "authorize_url"), [
    ('google', "https://accounts.google.com/o/oauth2/v2/auth?"),
    ('microsoft', "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?"),
])
def test_login_live_config(app: Flask, client: AppClient, provider: str, authorize_url: str) -> None:
    """Start a login using the provider's real config, fetched over the network, to detect changes on their end.
    This includes the issuer: Authlib raises an error if it is not the one we expect.
    (GitHub is not included because it has no config to fetch; its URLs are set in our code.)"""
    with app.test_request_context():
        auth_url = url_for('oauth.auth', provider_name=provider, _external=True)

    response = client.get(f'/oauth/login/{provider}')
    assert response.status_code == 302
    assert response.location.startswith(authorize_url)
    assert redirect_params(response)['redirect_uri'] == auth_url

@pytest.mark.parametrize("anon_first", [True, False])
def test_anon_signup(app: Flask, client: AppClient, providers: FakeProviders, anon_first: bool) -> None:
    """Test initial login/signup with and without the anon option,
    *and* test that a second login with the other option does not change whether the user is anonymous."""
    for anon in (anon_first, not anon_first):
        with client:  # so we can access session
            response = google_login(client, providers, anon=1 if anon else None)
            assert response.status_code == 302
            assert response.location == url_for(app.config['DEFAULT_LOGIN_ENDPOINT'])

            sessauth = get_auth()
            assert sessauth.user
            assert sessauth.user.auth_provider == 'google'
            assert not sessauth.is_admin
            assert sessauth.cur_class is None

            row = get_db().execute("SELECT * FROM users WHERE id=?", [sessauth.user_id]).fetchone()
            if anon_first:
                # Anonymous usernames are three capitalized words concatenated
                assert re.match(r"^(?:[A-Z][a-z]+){3}$", sessauth.user.display_name)
                # No personal info is stored
                assert row['full_name'] == sessauth.user.display_name
                assert row['email'] is None
                assert row['auth_name'] is None
            else:
                assert sessauth.user.display_name == 'Google User'
                assert row['email'] == 'google_test@example.com'

            # Follow the redirect and check for the flashed message
            page = client.get(response.location)
            warned = "tried to log in anonymously, but this account was already registered" in page.text
            assert warned == (anon and not anon_first)

        # Log out (so second iteration tests a fresh login)
        client.logout()

def test_unfinished_login_is_forgotten(app: Flask, client: AppClient, providers: FakeProviders) -> None:
    """Test that options from a login that was never finished do not affect the next login."""
    start_login(client, 'google', anon=1, next='/something_random/')

    with client:  # so we can access session
        response = google_login(client, providers)
        assert response.location == url_for(app.config['DEFAULT_LOGIN_ENDPOINT'])
        user = get_auth().user
        assert user
        assert user.display_name == 'Google User'

@pytest.mark.parametrize("public_email", [None, 'public@example.com'])
def test_github_login(app: Flask, client: AppClient, providers: FakeProviders, public_email: str | None) -> None:
    """Test a full GitHub login, with email fetched separately if the user does not share one publicly"""
    providers.responses[f"{GITHUB_API_URL}/user"]['email'] = public_email

    response = client.get('/oauth/login/github')
    assert response.status_code == 302
    assert response.location.startswith("https://github.com/login/oauth/authorize?")
    state = redirect_params(response)['state']

    with client:  # so we can access session
        response = client.get('/oauth/auth/github', query_string={'code': 'test-code', 'state': state})
        assert response.status_code == 302
        assert response.location == url_for(app.config['DEFAULT_LOGIN_ENDPOINT'])

        expected_urls = [GITHUB_TOKEN_URL, f"{GITHUB_API_URL}/user"]
        if public_email is None:
            expected_urls.append(f"{GITHUB_API_URL}/user/emails")
        assert providers.requested_urls == expected_urls

        user = get_auth().user
        assert user
        assert user.display_name == 'GitHub User'
        assert user.auth_provider == 'github'

        row = get_db().execute(
            "SELECT * FROM users JOIN auth_external ON auth_external.user_id=users.id WHERE users.id=?", [user.id]
        ).fetchone()
        assert row['email'] == (public_email or 'github_test@example.com')
        assert row['auth_name'] == 'octotest'
        assert row['ext_id'] == '54321'  # GitHub's integer ID, stored as text

@pytest.mark.parametrize(("issuer", "tenant_id", "valid"), [
    ("https://login.microsoftonline.com/tenant-1/v2.0", "tenant-1", True),
    ("https://login.microsoftonline.com/tenant-1/v2.0", "tenant-2", False),
    ("https://login.microsoftonline.com/{tenantid}/v2.0", None, False),
    ("https://malicious.site/tenant-1/v2.0", "tenant-1", False),
])
def test_microsoft_login_issuer(
    app: Flask, client: AppClient, providers: FakeProviders, issuer: str, tenant_id: str | None, valid: bool
) -> None:
    """Test a full Microsoft login.
    Microsoft's issuer handling is non-standard, so Authlib's own issuer checks reject it by default."""
    claims = {'iss': issuer}
    if tenant_id is not None:
        claims['tid'] = tenant_id

    with client:  # so we can access session
        response = finish_login(client, providers, 'microsoft', start_login(client, 'microsoft'), claims)
        if valid:
            assert response.status_code == 302
            assert response.location == url_for(app.config['DEFAULT_LOGIN_ENDPOINT'])
            user = get_auth().user
            assert user
            assert user.display_name == 'Microsoft User'
            assert user.auth_provider == 'microsoft'
        else:
            assert_login_rejected(response)

@pytest.mark.parametrize("callback_args", [
    {'code': 'test-code', 'state': 'wrong'},
    {'code': 'test-code'},
    {'error': 'access_denied'},
])
def test_callback_failure(client: AppClient, providers: FakeProviders, callback_args: dict[str, str]) -> None:
    """Test callbacks with an invalid or missing state (possible CSRF) or an error from the provider"""
    start_login(client, 'google')
    providers.requested_urls.clear()

    with client:  # so we can access session
        response = client.get('/oauth/auth/google', query_string=callback_args)
        assert_login_rejected(response)
        assert providers.requested_urls == []  # rejected before the code was used

        page = client.get(response.location)
        assert "Authentication error." in page.text

@pytest.mark.usefixtures("providers")
def test_retry_after_failure(client: AppClient) -> None:
    """Test that a login's options still apply if it fails, even with no state in the callback, and the user tries
    again with another provider"""
    next_url = '/something_random/?a=1&b=2'
    start_login(client, 'google', anon=1, next=next_url)
    response = client.get('/oauth/auth/google', query_string={'error': 'access_denied'})
    assert response.status_code == 302

    # Follow the redirect, then use the login page's own link to try again
    page = client.get(response.location)
    link = re.search(r'href="(/oauth/login/github[^"]*)"', page.text)
    assert link
    state = redirect_params(client.get(html.unescape(link.group(1))))['state']

    with client:  # so we can access session
        response = client.get('/oauth/auth/github', query_string={'code': 'test-code', 'state': state})
        assert response.location == next_url
        row = get_db().execute("SELECT * FROM users WHERE id=?", [get_auth().user_id]).fetchone()
        assert row['email'] is None
        assert row['full_name'] != 'GitHub User'

def test_unsafe_next_url(app: Flask, client: AppClient, providers: FakeProviders) -> None:
    """Test that a login does not redirect to an external next URL.  (test_retry_after_failure covers a local one.)"""
    with app.test_request_context():
        default_url = url_for(app.config['DEFAULT_LOGIN_ENDPOINT'])

    response = google_login(client, providers, next="https://malicious.site/login")
    assert response.status_code == 302
    assert response.location == default_url

def test_update_user_details(client: AppClient, providers: FakeProviders) -> None:
    """Test that subsequent logins update the same user's name/email if changed at provider."""
    user_ids = []
    for name, email in [('Old Name', 'old@example.com'), ('New Name', 'new@example.com')]:
        with client:  # so we can access session
            google_login(client, providers, {'name': name, 'email': email})
            user_id = get_auth().user_id
            assert user_id
            user_ids.append(user_id)
            row = get_db().execute("SELECT * FROM users WHERE id=?", [user_id]).fetchone()
            assert row['full_name'] == name
            assert row['email'] == email
        client.logout()

    assert user_ids[0] == user_ids[1]
