from http import HTTPStatus
from typing import Any, TypeAlias

import openai
from flask import current_app

from .auth import get_auth

OpenAIChatMessage: TypeAlias = openai.types.chat.ChatCompletionMessageParam
ChatStream: TypeAlias = openai.AsyncStream[openai.types.chat.ChatCompletionChunk]


class OpenAIClient:
    """Client for interacting with OpenAI or compatible API endpoints."""

    def __init__(self, model: str, api_key: str, *, base_url: str | None = None):
        """Initialize an OpenAI client.

        Args:
            model: The model identifier to use for completions
            api_key: The API key for authentication
            base_url: Optional base URL for non-OpenAI providers
        """
        if base_url:
            self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
        else:
            self._client = openai.AsyncOpenAI(api_key=api_key)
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
            response_txt += "\n\n[error: maximum length exceeded]"

        return response.model_dump(), response_txt.strip()

    async def stream_completion(self, messages: list[OpenAIChatMessage], completion_args: dict[str, Any]) -> ChatStream:
        """Stream a completion from the LLM.

        Args:
            messages: A list of chat messages in OpenAI format
            completion_args: A dictionary of additional named arguments to pass to the API

        Returns:
            An async generator that will yield chunks of the response.

        Note:
            If an error occurs, the function will raise a RuntimeError with a
            user-suitable error message.
        """
        try:
            stream: ChatStream = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=True,
                stream_options={'include_usage': True},
                **completion_args
            )

        except openai.APIError as e:
            user_msg, log_msg = self._translate_openai_error(e)
            current_app.logger.error(log_msg)
            raise RuntimeError(user_msg) from e

        return stream
