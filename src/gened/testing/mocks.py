# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import asyncio
import datetime as dt
import time
from collections.abc import Awaitable, Callable
from typing import Any

from openai.types.chat import ChatCompletionMessage
from openai.types.chat.chat_completion import ChatCompletion, Choice

DUMMY_CONTENT = "x " * 500


def _create_dummy_completion(content: str = DUMMY_CONTENT) -> ChatCompletion:
    return ChatCompletion(
        id="fakeid",
        model="gpt-3.5-turbo",
        object="chat.completion",
        choices=[
            Choice(
                finish_reason="stop",
                index=0,
                message=ChatCompletionMessage(
                    content=content,
                    role="assistant",
                ),
            )
        ],
        created=int(dt.datetime.now(tz=dt.UTC).timestamp()),
    )


def mock_completion(delay: float = 0.0) -> Callable[..., ChatCompletion]:
    def mock(*_args: Any, **_kwargs: Any) -> ChatCompletion:
        time.sleep(delay)
        return _create_dummy_completion()
    return mock


def mock_async_completion(delay: float = 0.0, content: str = DUMMY_CONTENT) -> Callable[..., Awaitable[ChatCompletion]]:
    async def mock(*_args: Any, **_kwargs: Any) -> ChatCompletion:
        await asyncio.sleep(delay)
        return _create_dummy_completion(content)
    return mock
