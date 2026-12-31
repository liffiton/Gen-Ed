# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import json
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from functools import wraps
from sqlite3 import Row
from typing import Any, Concatenate, ParamSpec, TypeAlias, TypeVar

from flask import current_app, flash, render_template

from .auth import get_auth
from .db import get_db
from .openai_client import (
    CompletionUsage,
    OpenAIChatMessage,
    OpenAIClient,
)

ChatMessage: TypeAlias = OpenAIChatMessage


@dataclass
class LLM:
    """Manages access to language models with token tracking and lazy client initialization."""
    provider: str
    shortname: str
    model: str
    endpoint: str | None  # if None, use the default OpenAI endpoint
    api_key: str | None
    default_params: dict[str, Any] | None
    tokens_remaining: int | None = None  # None if current user is not using tokens
    _client: OpenAIClient | None = field(default=None, init=False, repr=False)  # Instantiated only when needed

    def make_args(self, extra_args: dict[str, Any] | None) -> dict[str, Any]:
        completion_args: dict[str, Any] = dict()
        if self.default_params:
            completion_args |= self.default_params
        if extra_args:
            completion_args |= extra_args

        return completion_args

    async def get_completion(self, *, prompt: str | None = None, messages: list[OpenAIChatMessage] | None = None, extra_args: dict[str, Any] | None = None) -> tuple[dict[str, str], str]:
        """Get a completion from the language model.

        Args:
            prompt: A single string to send as a user message [deprecated: use messages]
            messages: A list of chat messages in OpenAI format
            extra_args: A dictionary of additional named arguments to pass to the API

        Only one of prompt or messages should be used in a call.

        The client is lazily instantiated on first use.

        Delegates to OpenAIClient.get_completion() (see openai_client.py)
        """
        assert self.api_key is not None
        if self._client is None:
            self._client = OpenAIClient(self.model, self.api_key, base_url=self.endpoint)

        # handle 'old-style' prompt parameter
        if messages is None:
            assert prompt is not None
            messages = [{"role": "user", "content": prompt}]

        completion_args = self.make_args(extra_args)
        return await self._client.get_completion(messages, completion_args)

    def stream_completion(self, *, messages: list[OpenAIChatMessage], extra_args: dict[str, Any] | None = None) -> AsyncGenerator[str | CompletionUsage, None]:
        """Stream a completion from the language model.

        Args:
            messages: A list of chat messages in OpenAI format
            extra_args: A dictionary of additional named arguments to pass to the API

        The client is lazily instantiated on first use.

        Delegates to OpenAIClient.stream_completion() (see openai_client.py)
        """
        assert self.api_key is not None
        if self._client is None:
            self._client = OpenAIClient(self.model, self.api_key, base_url=self.endpoint)

        completion_args = self.make_args(extra_args)
        return self._client.stream_completion(messages, completion_args)

    async def get_multi_completion(self, sys_prompt: str, user_prompts: list[str], extra_args: dict[str, Any] | None = None) -> tuple[dict[str, str], str]:
        """Get a completion from the language model
        following a series of prompts from the user.
        """
        messages: list[ChatMessage] = [
            {'role': 'system', 'content': sys_prompt},
        ]

        for user_prompt in user_prompts:
            messages.append({'role': 'user', 'content': user_prompt})
            response, response_txt = await self.get_completion(messages=messages, extra_args=extra_args)
            messages.append({'role': 'assistant', 'content': response_txt})

        return response, response_txt  # type: ignore [possibly-undefined] # these are fine as long as user_prompts is not empty


class LLMConfigError(Exception):
    """Base class for errors when no LLM is available to the current user."""
    user_message: str  # an explanation to show to the user; set in each subclass

class ClassDisabledError(LLMConfigError):
    user_message = "Error: The current class is archived or disabled."

class NoKeyFoundError(LLMConfigError):
    user_message = "Error: No API key set.  An API key must be set by the instructor before this page can be used."

class NoTokensError(LLMConfigError):
    user_message = "You have used all of your free queries.  If you are using this application in a class, please connect using the link from your class for continued access.  Otherwise, you can create a class and add an API key or contact us if you want to continue using this application."

class DBMissingModelError(Exception):
    def __init__(self, model_name: str):
        super().__init__(f"Configured model shortname not found in active system models: {model_name}")


def get_llm(*, use_system_key: bool, spend_token: bool) -> LLM:
    ''' Get an LLM object configured based on the arguments and the current
    context (user and class).

    Arguments:
      use_system_key:  If True, will return the system model along with the
                       system API key.

      spend_token:     If not using a system key and not in a class with some
                       other model/key provision, require >0 tokens and spend one
                       if available (else throw an error).

    Returns:
      LLM object.

    Raises various exceptions in cases where a key and model are not available.
    '''
    db = get_db()

    if use_system_key:
        return get_system_llm()

    auth = get_auth()

    # Get class data, if there is an active class
    if auth.cur_class is not None:
        if not auth.can_use_cur_class:
            raise ClassDisabledError

        class_row = db.execute("""
            SELECT
                COALESCE(consumers.llm_api_key, classes_user.llm_api_key) AS llm_api_key,
                COALESCE(consumers.model_id, classes_user.model_id) AS model_id,
                classes_user.creator_user_id
            FROM classes
            LEFT JOIN classes_lti
              ON classes.id = classes_lti.class_id
            LEFT JOIN consumers
              ON classes_lti.lti_consumer_id = consumers.id
            LEFT JOIN classes_user
              ON classes.id = classes_user.class_id
            WHERE classes.id = ?
        """, [auth.cur_class.class_id]).fetchone()

        if class_row['llm_api_key']:
            return get_model(class_row['model_id'], api_key=class_row['llm_api_key'])

        # here, we have an active class with no API key:
        # only the creator/owner of the class can proceed (using tokens if they have any)
        if auth.user_id != class_row['creator_user_id']:
            # everyone else gets a No API Key error
            raise NoKeyFoundError

    assert auth.user is not None

    if auth.user.auth_provider == "local":
        return get_system_llm()

    tokens = auth.user.query_tokens

    if tokens <= 0:
        raise NoTokensError

    if spend_token:
        # user.tokens > 0, so decrement it and use the system key
        db.execute("UPDATE users SET query_tokens=query_tokens-1 WHERE id=?", [auth.user_id])
        db.commit()
        tokens -= 1

    system_llm = get_system_llm()
    system_llm.tokens_remaining = tokens
    return system_llm


# For decorator type hints
P = ParamSpec('P')
R = TypeVar('R')
ErrorResponse = tuple[str | dict[str, str], int]  # error will be a rendered template or JSON with an error status code


def with_llm(*, spend_token: bool, is_api: bool = False, use_system_key: bool = False) -> Callable[[Callable[Concatenate[LLM, P], R]], Callable[P, R | ErrorResponse]]:
    '''Decorate a view function that requires an LLM and API key.

    Provides the LLM as the first positional argument of the wrapped function.
    Callers of the decorated function do not pass it.

    Checks that the current user has access to an LLM and API key (configured
    in an LTI consumer or user-created class), then passes the appropriate
    LLM config to the wrapped view function, if granted.

    Arguments:
      spend_token:    If True *and* the user is using tokens, then check
                      that they have tokens remaining and decrement their
                      tokens.
      is_api:         Specify if this request is for an API endpoint (to
                      return errors in JSON rather than redirecting)
      use_system_key: If True, all users can access this, and they use the
                      system API key and model.
    '''
    def decorator(f: Callable[Concatenate[LLM, P], R]) -> Callable[P, R | ErrorResponse]:
        @wraps(f)
        def decorated_function(*args: P.args, **kwargs: P.kwargs) -> R | ErrorResponse:
            try:
                llm = get_llm(use_system_key=use_system_key, spend_token=spend_token)
            except LLMConfigError as e:
                if is_api:
                    return {"error": e.user_message}, 400
                flash(e.user_message, "warning")
                return render_template("error.html"), 400

            return f(llm, *args, **kwargs)
        return decorated_function
    return decorator

def get_system_llm() -> LLM:
    """Get the configured system model, set up to use the system API key.

    Raises DBMissingModelError if it is not an active system model in the database.
    """
    shortname = current_app.config["SYSTEM_MODEL_SHORTNAME"]
    # Users' custom models can have any name, so they must be excluded here.
    row = get_db().execute(
        "SELECT id FROM models WHERE shortname = ? AND scope = 'system' AND active", [shortname]
    ).fetchone()
    if not row:
        raise DBMissingModelError(shortname)

    # The key may be missing when running a CLI command without a full server environment.
    return get_model(row['id'], api_key=current_app.config.get("SYSTEM_API_KEY"))


def get_model(model_id: int, *, api_key: str | None) -> LLM:
    """Get a model from the database by id, set up to use the given API key."""
    db = get_db()
    model_row = db.execute("""
        SELECT
            p.name AS provider,
            m.shortname,
            m.model,
            COALESCE(m.custom_endpoint, p.endpoint) AS endpoint,
            m.default_params
        FROM models AS m
        JOIN llm_providers AS p ON p.id=m.provider_id
        WHERE m.id = ?
    """, [model_id]).fetchone()
    assert model_row is not None

    return LLM(
        provider=model_row['provider'],
        shortname=model_row['shortname'],
        model=model_row['model'],
        endpoint=model_row['endpoint'],
        api_key=api_key,
        default_params=json.loads(model_row['default_params']),
    )


def get_models(plus_id : int | None = None) -> list[Row]:
    """Get all active language models from the database.
    The plus_id argument can be used to add a currently-selected model to the
    list even if it is not marked as active in the database.
    """
    db = get_db()
    auth = get_auth()

    models = db.execute("""
        SELECT
            m.id,
            p.name AS provider,
            m.shortname,
            m.model,
            COALESCE(m.custom_endpoint, p.endpoint) AS endpoint,
            m.default_params,
            m.active
        FROM models AS m
        JOIN llm_providers AS p ON p.id=m.provider_id
        WHERE
            ( m.active AND (m.scope = 'system' OR m.owner_id = ?) )
            OR m.id = ?
        ORDER BY p.name, m.shortname
    """, [auth.user_id, plus_id]).fetchall()
    return models
