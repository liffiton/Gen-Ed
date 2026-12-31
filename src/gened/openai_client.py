import ssl
import threading
from collections.abc import AsyncGenerator
from http import HTTPStatus
from typing import Any, TypeAlias

import httpx2  # installed by openai
import openai
import openai.types.chat
from flask import current_app

from .auth import get_auth

OpenAIChatMessage: TypeAlias = openai.types.chat.ChatCompletionMessageParam
CompletionUsage: TypeAlias = openai.types.CompletionUsage

MAX_LENGTH_NOTICE = "\n\n[error: maximum length exceeded]"


class LLMResponseError(Exception):
    """ The LLM failed to produce a usable response.  Its message is suitable for showing to users. """


_thread_local = threading.local()


def _get_ssl_context() -> ssl.SSLContext:
    """ Return an SSL context shared by all clients in the current thread.

    By default, every client loads the system's CA certificates into its own
    context.  Those use a lot of memory that isn't visible to Python's garbage
    collector, so they accumulate when a new client is created for each request.

    The context must not be shared between threads.  httpcore2 modifies it (by
    calling `set_alpn_protocols()`) before every TLS handshake, which can corrupt
    a handshake that another thread is starting with the same context.
    """
    context: ssl.SSLContext | None = getattr(_thread_local, "ssl_context", None)
    if context is None:
        context = httpx2.create_ssl_context()
        _thread_local.ssl_context = context
    return context


class OpenAIClient:
    """Client for interacting with OpenAI or compatible API endpoints."""

    def __init__(self, model: str, api_key: str, *, base_url: str | None = None):
        """Initialize an OpenAI client.

        Args:
            model: The model identifier to use for completions
            api_key: The API key for authentication
            base_url: Optional base URL for non-OpenAI providers
        """
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=base_url or None,  # None == the default OpenAI endpoint
            http_client=openai.DefaultAsyncHttpxClient(verify=_get_ssl_context()),
        )
        self._model = model

    def _translate_openai_error(self, e: openai.APIError) -> tuple[str, str]:  # noqa: PLR0912, C901 (it's just going to be branchy)
        common_error_text = "Error ({error_type}).  Something went wrong with this query.  The error has been logged, and we'll work on it.  For now, please try again."

        auth = get_auth()
        if auth.cur_class:
            log_msg = f"OpenAI {type(e).__name__} [class {auth.cur_class.class_id}:{auth.cur_class.class_name}]: {e}"
        else:
            log_msg = f"OpenAI {type(e).__name__}: {e}"

        match e:
            case openai.APITimeoutError():
                user_msg = "Error (APITimeoutError).  The system timed out producing the response.  Please try again."
            case openai.APIStatusError(status_code=HTTPStatus.PAYMENT_REQUIRED):
                user_msg = "Error (402 Payment Required).  The API key may have exceeded its budget.  The person who manages the key should check billing and spending limits with the LLM provider."
            case openai.RateLimitError():
                if "exceeded your current quota" in str(e):
                    user_msg = "Error (RateLimitError).  The API key for this class has exceeded its current quota (https://platform.openai.com/docs/guides/rate-limits/usage-tiers).  The instructor should check their API plan and billing details."
                elif "have no credits remaining" in str(e):
                    user_msg = "Error (RateLimitError).  The API key for this class has no credits remaining.  The instructor should check their LLM provider API plan and billing details.  This tool will not work until credits are added."
                else:
                    user_msg = "Error (RateLimitError).  The system is receiving too many requests right now.  Please try again in one minute."
            case openai.AuthenticationError():
                user_msg = "Error (AuthenticationError).  The API key set by the instructor for this class is invalid.  A valid API key is needed for this application to work."
            case openai.BadRequestError():
                if "API key not valid" in str(e):
                    user_msg = "Error (BadRequestError).  The API key set by the instructor for this class is invalid.  A valid API key is needed for this application to work."
                elif "maximum context length" in str(e):
                    user_msg = "Error (BadRequestError).  Your query is too long for the model to process.  Please reduce the length of your input."
                else:
                    user_msg = common_error_text.format(error_type='BadRequestError')
            case openai.NotFoundError():
                user_msg = f"Error (NotFoundError).  The API endpoint {self._client.base_url} returned a 404.  It is probably not the correct URL."
            case _:
                user_msg = common_error_text.format(error_type='APIError')
                log_msg = "[!no special case!] " + log_msg

        return user_msg, log_msg

    async def get_completion(self, messages: list[OpenAIChatMessage], completion_args: dict[str, Any]) -> tuple[dict[str, str], str]:
        """Get a completion from the LLM.

        Args:
            messages: A list of chat messages in OpenAI format
            completion_args: A dictionary of additional named arguments to pass to the API

        Returns:
            A tuple containing:
            - The raw API response as a dict
            - The response text (stripped)

        Note:
            If an error occurs, the dict will contain an 'error' key with the error details,
            and the text will contain a user-friendly error message.
        """
        try:
            response = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                **completion_args
            )

        except openai.APIError as e:
            user_msg, log_msg = self._translate_openai_error(e)
            current_app.logger.error(log_msg)
            return {'error': str(e)}, user_msg

        choice = response.choices[0]
        response_txt = choice.message.content or ""

        if choice.finish_reason == "length":  # "length" if max_completion_tokens reached
            response_txt += MAX_LENGTH_NOTICE

        return response.model_dump(), response_txt.strip()

    async def stream_completion(self, messages: list[OpenAIChatMessage], completion_args: dict[str, Any]) -> AsyncGenerator[str | CompletionUsage, None]:
        """Stream a completion from the LLM, yielding pieces of the response text
        and then the token usage (if the API provides it).

        Args:
            messages: A list of chat messages in OpenAI format
            completion_args: A dictionary of additional named arguments to pass to the API

        Raises:
            LLMResponseError: if there is no usable response, due to an API
            error (when making the request or at any point while streaming),
            the provider's content filter, or an empty response.
        """
        is_empty = True

        try:
            stream: openai.AsyncStream[openai.types.chat.ChatCompletionChunk] = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=True,
                stream_options={'include_usage': True},
                **completion_args
            )
            async for chunk in stream:
                if chunk.choices:
                    choice = chunk.choices[0]
                    delta = choice.delta.content or ""

                    if choice.finish_reason == "content_filter":
                        current_app.logger.error(f"LLM response stopped by content filter (model {self._model})")
                        msg = "The response was stopped by the LLM provider's content filter.  Please try rephrasing your message."
                        raise LLMResponseError(msg)
                    if choice.finish_reason == "length":  # "length" if max_completion_tokens reached
                        delta += MAX_LENGTH_NOTICE

                    if delta.strip():
                        is_empty = False
                    if delta:
                        yield delta
                elif chunk.usage is not None:
                    # usage available in the final chunk
                    yield chunk.usage

        except openai.APIError as e:
            user_msg, log_msg = self._translate_openai_error(e)
            current_app.logger.error(log_msg)
            raise LLMResponseError(user_msg) from e

        if is_empty:
            current_app.logger.error(f"Empty response from LLM (model {self._model})")
            msg = "The LLM returned an empty response.  Please try again."
            raise LLMResponseError(msg)
