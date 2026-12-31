# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import ssl
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx2

from gened import openai_client


def _create_clients() -> tuple[int, ssl.SSLContext]:
    """ Create several clients.  Return the number of SSL contexts created and the thread's context. """
    with patch("httpx2.create_ssl_context", wraps=httpx2.create_ssl_context) as create:
        for _ in range(3):
            openai_client.OpenAIClient("model", "key", base_url="http://localhost/v1")
        context = openai_client._get_ssl_context()  # noqa: SLF001
    # Each client's transport also passes its `verify` argument through this function,
    # but only a call without a context creates a new one.
    created = [call for call in create.call_args_list if call.kwargs.get("verify", True) is True]
    return len(created), context


def test_ssl_context_per_thread() -> None:
    """ Clients share an SSL context within a thread, but never between threads (see _get_ssl_context()). """
    results = []
    for _ in range(2):
        # A new executor each time, so each call runs in a new thread with no existing context.
        with ThreadPoolExecutor(max_workers=1) as executor:
            results.append(executor.submit(_create_clients).result())

    (count1, context1), (count2, context2) = results
    assert count1 == 1
    assert count2 == 1
    assert context1 is not context2
