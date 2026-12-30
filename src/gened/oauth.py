# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from collections.abc import Mapping
from typing import Any, get_args

from authlib.integrations.flask_client import (
    OAuth,
    OAuthError,
)
from flask import (
    Blueprint,
    Flask,
    abort,
    current_app,
    flash,
    redirect,
    request,
    session,
    url_for,
)
from werkzeug.wrappers.response import Response

from .auth import (
    AuthProviderExt,
    LoginData,
    ext_login_update_or_create,
    generate_anon_username,
    get_last_class,
    set_session_auth_class,
    set_session_auth_user,
)
from .redir import safe_redirect

GOOGLE_CONF_URL = "https://accounts.google.com/.well-known/openid-configuration"
# Microsoft docs: https://learn.microsoft.com/en-us/azure/active-directory/develop/v2-protocols-oidc
MICROSOFT_CONF_URL = "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"
# The multi-tenant endpoint's issuer is this literal template; ID tokens have the user's tenant ID filled in.
MICROSOFT_ISSUER = "https://login.microsoftonline.com/{tenantid}/v2.0"
NEXT_URL_SESSION_KEY = "__gened_next_url"
ANON_LOGIN_SESSION_KEY = "__gened_anon_login"


bp = Blueprint('oauth', __name__)
_oauth = OAuth()

def init_app(app: Flask) -> None:
    """ Register SSO handlers with authlib.
    Note: _oauth.register() automatically loads client ID and secret from app config (see base.py)
    """
    _oauth.init_app(app)
    conf = app.config
    if "GOOGLE_CLIENT_SECRET" in conf:
        _oauth.register(
            name='google',
            server_metadata_url=GOOGLE_CONF_URL,
            client_kwargs={'scope': 'openid email profile'},
        )
    if "GITHUB_CLIENT_SECRET" in conf:
        _oauth.register(
            name='github',
            api_base_url='https://api.github.com/',
            access_token_url='https://github.com/login/oauth/access_token',  # noqa: S106 -- it's not an actual access token
            authorize_url='https://github.com/login/oauth/authorize',
            userinfo_endpoint='https://api.github.com/user',
            client_kwargs={'scope': 'user:email'},
        )
    if "MICROSOFT_CLIENT_SECRET" in conf:
        _oauth.register(
            name='microsoft',
            server_metadata_url=MICROSOFT_CONF_URL,
            issuer=MICROSOFT_ISSUER,
            client_kwargs={'scope': 'openid email profile'},
        )


@bp.route('/login/<string:provider_name>')
def login(provider_name: AuthProviderExt) -> Response:
    if provider_name not in get_args(AuthProviderExt):
        abort(404)

    client = _oauth.create_client(provider_name)
    if not client:
        abort(404)

    # Store the next URL and any request for anonymous user-creation in session, as simplest way for them to be
    # accessible in auth() below.  Always set both, to replace any values left by an earlier, unfinished login.
    session[NEXT_URL_SESSION_KEY] = request.args.get('next')
    session[ANON_LOGIN_SESSION_KEY] = bool(request.args.get('anon'))

    redirect_uri = url_for('.auth', provider_name=provider_name, _external=True)
    redir = client.authorize_redirect(redirect_uri)
    assert isinstance(redir, Response)
    return redir


def _userinfo_to_logindata(user: dict[str, Any], *, anonymize: bool) -> LoginData:
    ext_id = user.get('sub') or user.get('id')
    assert ext_id is not None

    if anonymize:
        return LoginData(
            ext_id=ext_id,
            full_name=generate_anon_username(),
            anon=True,
        )
    else:
        return LoginData(
            ext_id=ext_id,
            email=user.get('email'),
            full_name=user.get('name'),
            auth_name=user.get('login'),
            anon=False,
        )


def _is_valid_microsoft_issuer(claims: Mapping[str, Any], issuer: str) -> bool:
    """ Check that an ID token's issuer is Microsoft's, for the tenant given in the token's 'tid' claim. """
    tenant_id = claims.get('tid')
    return isinstance(tenant_id, str) and issuer == MICROSOFT_ISSUER.replace('{tenantid}', tenant_id)


@bp.route('/auth/<string:provider_name>')
def auth(provider_name: AuthProviderExt) -> Response:
    if provider_name not in get_args(AuthProviderExt):
        abort(404)

    client = _oauth.create_client(provider_name)
    if not client:
        abort(404)

    # Get the options stored in login().  They are only cleared after a successful login (below).
    next_url = session.get(NEXT_URL_SESSION_KEY)
    anonymize = bool(session.get(ANON_LOGIN_SESSION_KEY))

    try:
        if provider_name == 'microsoft':
            # Microsoft isn't *quite* OIDC compliant:
            #   https://github.com/MicrosoftDocs/azure-docs/issues/38427
            # So we have to check the 'iss' (issuer) claim ourselves.
            token = client.authorize_access_token(
                claims_options={'iss': {'essential': True, 'validate': _is_valid_microsoft_issuer}},
            )
        else:
            token = client.authorize_access_token()
    except OAuthError as e:
        # The message can contain text from the request's query string, so use %r to escape any newlines, etc.
        current_app.logger.error("OAuthError: %r", str(e))
        flash("Authentication error.  It has been logged, and we'll look into it.  For now, you could try to log in with a different service.", "danger")
        # Keep the login's options so they still apply if the user tries again.
        return redirect(url_for("auth.login", next=next_url, anon=1 if anonymize else None))

    user = token.get('userinfo') or client.userinfo()

    if not user.get('email') and not anonymize:
        # On Github, email will be null if user does not share email publicly, but we can enumerate
        # their email addresses using the user api and choose the one they have marked 'primary'
        # [https://github.com/authlib/loginpass/blob/master/loginpass/github.py]
        assert provider_name == 'github'
        response = client.get('user/emails')
        response.raise_for_status()
        data = response.json()
        user['email'] = next(item['email'] for item in data if item['primary'])

    # normalize user info from different providers into a common form
    # (anonymous login requests get anonymized user info, other than the external ID)
    user_normed = _userinfo_to_logindata(user, anonymize=anonymize)

    # Create a new user (with default # of free tokens) or update the existing if matched
    tokens = current_app.config.get('DEFAULT_TOKENS', 0)
    user_row = ext_login_update_or_create(provider_name, user_normed, query_tokens=tokens)

    # Get their last active class, if there is one (and it still exists and user has active role in it)
    last_class_id = get_last_class(user_row['id'])

    # Now, either the user existed or has been created.  Log them in!
    set_session_auth_user(user_row['id'])
    set_session_auth_class(last_class_id)

    # The login succeeded, so its options are no longer needed.
    session.pop(NEXT_URL_SESSION_KEY, None)
    session.pop(ANON_LOGIN_SESSION_KEY, None)

    # Redirect to the stored next URL if one has been stored *and* it is safe.
    # Otherwise, redirect to the default login endpoint.
    default_endpoint = current_app.config['DEFAULT_LOGIN_ENDPOINT']
    return safe_redirect(next_url or '', default_endpoint)
