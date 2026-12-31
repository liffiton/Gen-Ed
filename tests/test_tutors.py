# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests for tutors component serialization and data models."""

import json
import re
from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import MagicMock

import msgspec
import openai
import openai.resources.chat
import pytest
from flask import Flask
from openai.types import CompletionUsage
from openai.types.chat import ChatCompletionChunk
from werkzeug.datastructures import ImmutableMultiDict
from werkzeug.test import TestResponse

from components.tutors.data import TutorsDeletionHandler, fmt_analysis
from components.tutors.data_types import (
    ChatData,
    ContextDocument,
    GuidedAnalysis,
    GuidedObjectiveProgress,
    LearningObjective,
    TutorConfig,
)
from gened.db import get_db
from gened.testing.mocks import mock_async_completion
from tests.conftest import AppClient


def test_chat_data_roundtrip() -> None:
    """Test serializing and deserializing ChatData with various edge cases."""
    # Test with all fields including complex nested structures
    original = ChatData(
        id=1,
        user_id=11,
        user_json='{"display_name": "Test User"}',
        class_id=5,
        topic="Test topic with special chars: <>&'",
        context_name="ctx1",
        messages=[
            {'role': 'system', 'content': 'You are a tutor'},
            {'role': 'user', 'content': 'Hello'},
            {'role': 'assistant', 'content': 'Hi there'}
        ],
        usages=[{'prompt_tokens': 10, 'completion_tokens': 20}, {'prompt_tokens': 15, 'completion_tokens': 25}],
        mode="guided",
        analysis=GuidedAnalysis(
            summary='test',
            progress=[GuidedObjectiveProgress(objective='Vars', status='completed')]
        )
    )
    # Serialize
    json_bytes = msgspec.json.encode(original)
    # Deserialize
    restored = msgspec.json.decode(json_bytes, type=ChatData)
    # Verify all fields match
    assert restored == original
    assert restored.topic == original.topic
    assert restored.messages == original.messages
    assert restored.usages == original.usages
    assert restored.analysis == original.analysis

    # Test with empty strings and special values
    minimal = ChatData(
        id=2,
        user_id=12,
        topic="",
        messages=[],
        mode="inquiry"
    )
    json_bytes2 = msgspec.json.encode(minimal)
    restored2 = msgspec.json.decode(json_bytes2, type=ChatData)
    assert restored2 == minimal
    assert restored2.topic == ""
    assert restored2.messages == []


def test_tutor_config_roundtrip() -> None:
    """Test serializing and deserializing TutorConfig."""
    original = TutorConfig(
        name="Python Basics",
        topic="Introduction to Python",
        context="Learning context",
        documents=[ContextDocument(filename="notes.txt", text="Some notes", use_in={"setup", "chat"})],
        objectives=[
            LearningObjective(name="Variables", questions=["What is a variable?", "How to use variables?"]),
            LearningObjective(name="Functions", questions=["How do you define a function?"])
        ]
    )
    # Serialize using to_json (from ConfigItem)
    json_str = original.to_json()
    # Deserialize
    data = msgspec.json.decode(json_str)
    data['name'] = "Python Basics"
    # Convert dict objectives to LearningObjective objects (as from_row does)
    if data.get('objectives'):
        data['objectives'] = [msgspec.convert(obj, LearningObjective) for obj in data['objectives']]
    restored = msgspec.convert(data, TutorConfig)
    # Verify all fields match
    assert restored == original
    assert len(restored.documents) == len(original.documents)
    assert restored.documents[0].filename == original.documents[0].filename
    assert restored.documents[0].text == original.documents[0].text
    assert restored.documents[0].use_in == original.documents[0].use_in

    # Test with empty objectives
    minimal = TutorConfig(name="Minimal", topic="Test", objectives=[])
    json_str2 = minimal.to_json()
    data2 = msgspec.json.decode(json_str2)
    data2['name'] = "Minimal"
    data2['objectives'] = []
    restored2 = msgspec.convert(data2, TutorConfig)
    assert restored2 == minimal


def test_tutor_config_from_request_form() -> None:
    """Test creating TutorConfig from request form."""
    form: ImmutableMultiDict[str, Any] = ImmutableMultiDict([
        ('name', 'Python Basics'),
        ('topic', 'Introduction to Python'),
        ('context', 'Learning context'),
        ('document_filename[]', 'notes.txt'),
        ('document_text[]', 'Some notes about Python'),
        ('document_use_in[]', 'setup,chat'),
        ('objectives', 'Variables'),
        ('objectives', 'Functions'),
        ('questions[0]', 'What is a variable?'),
        ('questions[0]', 'How do you use variables?'),
        ('questions[1]', 'How do you define a function?'),
    ])

    config = TutorConfig.from_request_form(form)

    assert config.name == "Python Basics"
    assert config.topic == "Introduction to Python"
    assert len(config.documents) == 1
    assert config.documents[0].filename == "notes.txt"
    assert config.documents[0].text == "Some notes about Python"
    assert config.documents[0].use_in == {'setup', 'chat'}
    assert len(config.objectives) == 2
    assert config.objectives[0].name == "Variables"
    assert config.objectives[0].questions == ['What is a variable?', 'How do you use variables?']
    assert config.objectives[1].name == "Functions"
    assert config.objectives[1].questions == ['How do you define a function?']


@pytest.mark.parametrize(("username", "password", "user_id", "role_id", "class_enabled", "input_shown"), [
    ('testinstructor', 'testinstructorpassword', 13, 6, 1, True),  # only a student in class 2
    ('testinstructor', 'testinstructorpassword', 13, 6, 0, False),
    ('testuser', 'testpassword', 11, 4, 0, True),  # instructor in class 2
])
def test_chat_input_visibility(
    app: Flask, client: AppClient, username: str, password: str,
    user_id: int, role_id: int, class_enabled: int, input_shown: bool,
) -> None:
    """The message input is hidden from students (but not instructors) in archived classes."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE chats SET user_id=?, role_id=? WHERE id=1", [user_id, role_id])
        db.execute("UPDATE classes SET enabled=? WHERE id=2", [class_enabled])
        db.commit()

    client.login(username, password)
    client.get('/classes/switch/2')

    response = client.get('/tutor/1')
    assert response.status_code == 200
    assert 'user_msg_1' in response.text  # existing messages are always visible
    assert ('<textarea' in response.text) == input_shown


@pytest.mark.parametrize(("class_enabled", "role_active", "can_switch"), [
    (1, 1, True),
    (0, 1, False),
    (1, 0, False),
])
def test_chat_other_class_notice(
    app: Flask, client: AppClient, class_enabled: int, role_active: int, can_switch: bool,
) -> None:
    """A chat's owner is told why they can't post from another class, and can switch if that would help."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE classes SET enabled=? WHERE id=2", [class_enabled])
        db.execute("UPDATE roles SET active=? WHERE id=4", [role_active])
        db.commit()
    client.login('testuser', 'testpassword')
    client.get('/classes/switch/3')

    switch_url = '/classes/switch/2?next=/tutor/1'
    response = client.get('/tutor/1')
    assert response.status_code == 200
    assert 'This chat belongs to' in response.text
    assert (switch_url in response.text) == can_switch
    assert ('is archived or not one of your active classes' in response.text) != can_switch

    if can_switch:
        response = client.get(switch_url, follow_redirects=True)
        assert '<textarea' in response.text


@pytest.mark.parametrize(("username", "password", "cur_class", "chat_id"), [
    ('testuser', 'testpassword', 2, 2),  # instructor in the chat's class
    ('testadmin', 'testadminpassword', None, 1),  # admin with no current class
])
def test_chat_viewer_mode(
    client: AppClient, username: str, password: str, cur_class: int | None, chat_id: int,
) -> None:
    """Users viewing someone else's chat get a read-only view that identifies whose chat it is."""
    client.login(username, password)
    client.get(f'/classes/switch/{cur_class}' if cur_class else '/classes/leave/')

    response = client.get(f'/tutor/{chat_id}')
    assert response.status_code == 200
    assert f'user_msg_{chat_id}' in response.text

    assert 'Viewing chat by:' in response.text
    assert 'Your recent chats:' not in response.text
    assert 'This chat belongs to' not in response.text
    assert '<textarea' not in response.text
    assert re.search(r'<div class="chat_role chat_role_user">\s*Student\s*</div>', response.text)


def test_recent_chats(app: Flask, instructor: AppClient) -> None:
    """Recent chats show progress for guided chats, and the class only if it is not the current one."""
    analysis = {'summary': '', 'progress': [
        {'objective': 'a', 'status': 'completed'},
        {'objective': 'b', 'status': 'in progress'},
        {'objective': 'c', 'status': 'not started'},
    ]}
    guided = msgspec.json.encode({'topic': 'guided_topic', 'mode': 'guided', 'messages': [], 'analysis': analysis}).decode()
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO chats (chat_json, user_id, role_id) VALUES (?, 11, 7)", [guided])  # role 7 is in class 3
        db.commit()

    text = instructor.get('/tutor/1').text
    assert 'guided_topic' in text
    assert '1 of 3 complete' in text
    assert 'Class: USER002' in text
    assert 'Class: USER001' not in text
    assert text.count('aria-current="page"') == 1

    instructor.get('/classes/switch/3')
    text = instructor.get('/tutor/new').text
    assert 'Class: USER001' in text
    assert 'Class: USER002' not in text
    assert 'aria-current="page"' not in text


@pytest.mark.parametrize(("username", "password", "class_id", "chat_id"), [
    ('testuser', 'testpassword', 3, 1),  # owner, but in a different class than the chat's
    ('testuser', 'testpassword', 2, 2),  # instructor in the chat's class, not the owner
    ('testadmin', 'testadminpassword', 2, 1),  # admin, not the owner
    ('testuser2', 'testuser2password', None, 3),  # owner, but the chat has no class
])
def test_post_message_rejected(
    app: Flask, client: AppClient, username: str, password: str, class_id: int | None, chat_id: int,
) -> None:
    """Users who can view a chat but not post to it are rejected before it is changed or sent to an LLM."""
    client.login(username, password)
    if class_id is not None:
        client.get(f'/classes/switch/{class_id}')
    assert client.get(f'/tutor/{chat_id}').status_code == 200  # viewing is allowed

    response = client.post('/tutor/post_message.sse', data={'id': chat_id, 'message': 'new_user_msg'})
    assert response.status_code == 403

    assert 'new_user_msg' not in _get_chat_json(app, chat_id)


def _chunk(text: str, finish_reason: str | None = None) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate({
        'id': 'fakeid', 'created': 0, 'model': 'fake', 'object': 'chat.completion.chunk',
        'choices': [{'index': 0, 'delta': {'content': text}, 'finish_reason': finish_reason}],
    })


def _mock_llm(
    monkeypatch: pytest.MonkeyPatch, *items: ChatCompletionChunk | Exception, analysis: str | Exception = '',
) -> None:
    """ Mock the OpenAI API to stream the given chunks, and to return the given
    analysis for non-streaming requests.

    Exceptions are raised where they occur: by the request itself if first, or
    else partway through the stream.
    """
    async def stream() -> AsyncGenerator[ChatCompletionChunk, None]:
        for item in items:
            if isinstance(item, Exception):
                raise item
            yield item

    async def create(*_args: Any, **kwargs: Any) -> Any:
        if kwargs.get('stream'):
            if isinstance(items[0], Exception):
                raise items[0]
            return stream()
        if isinstance(analysis, Exception):
            raise analysis
        return await mock_async_completion(content=analysis)()

    monkeypatch.setattr(openai.resources.chat.AsyncCompletions, "create", create)


def _api_error() -> openai.APIError:
    return openai.APIError("api_error_details", request=MagicMock(), body=None)


def _get_events(response: TestResponse) -> list[dict[str, str]]:
    assert response.status_code == 200
    assert response.mimetype == 'text/event-stream'
    *events, end = response.text.split('\n\n')
    assert end == ''
    return [json.loads(event.removeprefix('data: ')) for event in events]


def _get_chat_json(app: Flask, chat_id: int) -> str:
    with app.app_context():
        row = get_db().execute("SELECT chat_json FROM chats WHERE id=?", [chat_id]).fetchone()
    assert isinstance(row['chat_json'], str)
    return row['chat_json']


def test_post_message_by_owner(app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A chat's owner can post to it from its class; the message, response, and token usage are saved."""
    usage = {'prompt_tokens': 10, 'completion_tokens': 20, 'total_tokens': 30}
    usage_chunk = _chunk('').model_copy(update={'choices': [], 'usage': CompletionUsage.model_validate(usage)})
    _mock_llm(monkeypatch, _chunk(''), _chunk('mock\n\n'), _chunk('response'), _chunk('', 'stop'), usage_chunk)

    response = instructor.post('/tutor/post_message.sse', data={'id': 1, 'message': 'new_user_msg'})
    assert _get_events(response) == [
        {'type': 'delta', 'text': 'mock\n\n'},
        {'type': 'delta', 'text': 'response'},
        {'type': 'done'},
    ]
    chat = json.loads(_get_chat_json(app, 1))
    assert chat['messages'][-2:] == [
        {'role': 'user', 'content': 'new_user_msg'},
        {'role': 'assistant', 'content': 'mock\n\nresponse'},
    ]
    assert len(chat['usages']) == 1
    assert chat['usages'][0].items() >= usage.items()


@pytest.mark.parametrize(("items", "message"), [
    ([openai.AuthenticationError("api_error_details", response=MagicMock(), body=None)], 'API key set by the instructor for this class is invalid'),
    ([_chunk('partial'), _api_error()], 'Something went wrong'),
    ([_chunk(''), _chunk(' ', 'stop')], 'empty response'),
    ([_chunk('partial'), _chunk('', 'content_filter')], 'content filter'),
])
def test_post_message_llm_failure(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch,
    items: list[ChatCompletionChunk | Exception], message: str,
) -> None:
    """Any failure while getting a response is reported to the user and leaves the chat unchanged."""
    _mock_llm(monkeypatch, *items)
    before = _get_chat_json(app, 1)

    response = instructor.post('/tutor/post_message.sse', data={'id': 1, 'message': 'new_user_msg'})
    events = _get_events(response)
    assert events[-1]['type'] == 'error'
    assert message in events[-1]['message']
    assert 'api_error_details' not in response.text
    assert not any(event['type'] == 'done' for event in events)
    assert _get_chat_json(app, 1) == before


@pytest.fixture
def guided_chat_id(app: Flask) -> int:
    """ A guided chat, with an existing analysis, that the `instructor` client can post to. """
    chat: dict[str, Any] = {'topic': 'guided_topic', 'mode': 'guided', 'messages': [], 'analysis': {'summary': 'old_summary', 'progress': []}}
    with app.app_context():
        db = get_db()
        cur = db.execute("INSERT INTO chats (chat_json, user_id, role_id) VALUES (?, 11, 4)", [json.dumps(chat)])
        db.commit()
        assert cur.lastrowid is not None
        return cur.lastrowid


@pytest.mark.parametrize(("analysis", "summary"), [
    ('{"summary": "new_summary", "progress": []}', 'new_summary'),
    (_api_error(), 'old_summary'),
])
def test_post_message_guided_analysis(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, guided_chat_id: int,
    analysis: str | Exception, summary: str,
) -> None:
    """A guided chat's analysis is updated after a response; if that fails, the response is unaffected."""
    _mock_llm(monkeypatch, _chunk('response', 'stop'), analysis=analysis)

    response = instructor.post('/tutor/post_message.sse', data={'id': guided_chat_id, 'message': 'new_user_msg'})
    assert _get_events(response) == [{'type': 'delta', 'text': 'response'}, {'type': 'done'}]
    chat = json.loads(_get_chat_json(app, guided_chat_id))
    assert chat['messages'][-1]['content'] == 'response'
    assert chat['analysis']['summary'] == summary


def _post_until_done(client: AppClient, chat_id: int, message: str) -> TestResponse:
    """ Post a message, but stop reading the response after the "done" event (before any analysis). """
    response = client.post('/tutor/post_message.sse', data={'id': chat_id, 'message': message}, buffered=False)
    for event in response.response:
        assert isinstance(event, bytes)
        if json.loads(event.removeprefix(b'data: '))['type'] == 'done':
            return response
    pytest.fail("No done event")


def test_post_message_disconnect_before_analysis(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, guided_chat_id: int,
) -> None:
    """The user is told the response is done before the analysis runs, and it still runs if they then disconnect."""
    _mock_llm(monkeypatch, _chunk('response', 'stop'), analysis='{"summary": "new_summary", "progress": []}')

    response = _post_until_done(instructor, guided_chat_id, 'new_user_msg')
    chat = json.loads(_get_chat_json(app, guided_chat_id))
    assert chat['messages'][-1]['content'] == 'response'
    assert chat['analysis']['summary'] == 'old_summary'

    response.close()
    chat = json.loads(_get_chat_json(app, guided_chat_id))
    assert chat['analysis']['summary'] == 'new_summary'


def test_post_message_during_analysis(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, guided_chat_id: int,
) -> None:
    """If the user sends a message during an analysis, no messages are lost, and the newer analysis is kept."""
    _mock_llm(monkeypatch, _chunk('response1', 'stop'), analysis='{"summary": "outdated", "progress": []}')
    first = _post_until_done(instructor, guided_chat_id, 'msg1')  # saved, but not yet analyzed

    _mock_llm(monkeypatch, _chunk('response2', 'stop'), analysis='{"summary": "newer", "progress": []}')
    second = instructor.post('/tutor/post_message.sse', data={'id': guided_chat_id, 'message': 'msg2'})
    assert _get_events(second)[-1]['type'] == 'done'

    _mock_llm(monkeypatch, analysis='{"summary": "outdated", "progress": []}')
    first.close()  # the first analysis now runs

    chat = json.loads(_get_chat_json(app, guided_chat_id))
    assert [msg['content'] for msg in chat['messages']] == ['msg1', 'response1', 'msg2', 'response2']
    assert chat['analysis']['summary'] == 'newer'


def test_post_message_during_response(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, guided_chat_id: int,
) -> None:
    """If the chat changes during a response (e.g., from another tab), the user gets an error, and the other change is kept."""
    _mock_llm(monkeypatch, _chunk('response1'), _chunk('', 'stop'), analysis='{"summary": "outdated", "progress": []}')
    first = instructor.post(
        '/tutor/post_message.sse', data={'id': guided_chat_id, 'message': 'msg1'}, buffered=False,
    )
    first_events = iter(first.response)
    assert b'response1' in next(first_events)  # started, but not yet saved

    _mock_llm(monkeypatch, _chunk('response2', 'stop'), analysis='{"summary": "newer", "progress": []}')
    second = instructor.post('/tutor/post_message.sse', data={'id': guided_chat_id, 'message': 'msg2'})
    assert _get_events(second)[-1]['type'] == 'done'
    after_second = _get_chat_json(app, guided_chat_id)

    remaining = b''.join(event for event in first_events if isinstance(event, bytes))
    assert b'"type":"error"' in remaining
    assert b'was not saved' in remaining
    assert b'"type":"done"' not in remaining

    assert _get_chat_json(app, guided_chat_id) == after_second
    chat = json.loads(after_second)
    assert [msg['content'] for msg in chat['messages']] == ['msg2', 'response2']
    assert chat['analysis']['summary'] == 'newer'


def test_chat_deleted_during_analysis(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, guided_chat_id: int,
) -> None:
    """A deleted chat stays deleted, even if an analysis was in progress."""
    _mock_llm(monkeypatch, _chunk('response', 'stop'), analysis='{"summary": "new_summary", "progress": []}')
    response = _post_until_done(instructor, guided_chat_id, 'msg')
    with app.app_context():
        TutorsDeletionHandler.delete_user_data(11)
        get_db().commit()

    response.close()  # the analysis now runs
    assert _get_chat_json(app, guided_chat_id) == '{}'


@pytest.mark.parametrize("opening", ['opening_msg', ''])
def test_new_guided_chat_opening(
    app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch, opening: str,
) -> None:
    """A guided chat starts with its tutor's opening message, or a generated one if there is none.  Neither case is analyzed."""
    _mock_llm(monkeypatch, _chunk('generated_msg', 'stop'), analysis='{"summary": "unexpected", "progress": []}')
    config = TutorConfig(name='tutor1', topic='t', context='c', opening_message=opening)
    with app.app_context():
        db = get_db()
        cur = db.execute(
            "INSERT INTO config_items (class_id, item_type, name, class_order, available, config) VALUES (2, 'guided_tutor', 'tutor1', 0, '0001-01-01', ?)",
            [config.to_json()],
        )
        db.commit()

    response = instructor.post('/tutor/new/guided', data={'tutor_id': cur.lastrowid})
    assert response.status_code == 302
    chat = json.loads(_get_chat_json(app, int(response.location.rpartition('/')[2])))
    assert [msg['content'] for msg in chat['messages'][1:]] == [opening or 'generated_msg']
    assert chat['analysis']['summary'] == ''


def test_post_message_class_disabled(app: Flask, client: AppClient) -> None:
    """A student can't post in an archived class, and the error is returned as JSON, not as an HTML page."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE chats SET user_id=13, role_id=6 WHERE id=1")
        db.execute("UPDATE classes SET enabled=0 WHERE id=2")
        db.commit()
    client.login('testinstructor', 'testinstructorpassword')  # a student in class 2
    client.get('/classes/switch/2')

    response = client.post('/tutor/post_message.sse', data={'id': 1, 'message': 'new_user_msg'})
    assert response.status_code == 400
    assert response.json is not None
    assert 'archived or disabled' in response.json['error']


def test_new_chat_llm_failure(app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new chat is not kept if generating its first message fails, even partway through."""
    _mock_llm(monkeypatch, _chunk('partial'), _api_error())

    response = instructor.post('/tutor/new/inquiry', data={'topic': 'new_topic'})
    assert response.status_code == 502
    assert 'Something went wrong' in response.text

    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM chats").fetchone()[0] == 3  # only the test data


def test_read_chat_with_analysis_from_database(app: Flask, client: AppClient) -> None:
    """Test reading chat with analysis data from database."""
    # Insert a chat with analysis data
    with app.app_context():
        db = get_db()
        chat_json = {
            "topic": "Python Basics",
            "mode": "guided",
            "messages": [
                {"role": "system", "content": "You are a tutor"},
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi there"}
            ],
            "usages": [{"prompt_tokens": 10, "completion_tokens": 20}],
            "analysis": {
                "summary": "Student progressing well",
                "progress": [
                    {"objective": "Variables", "status": "completed"}
                ]
            }
        }
        db.execute(
            "INSERT INTO chats (chat_json, user_id, role_id) VALUES (?, ?, ?)",
            [msgspec.json.encode(chat_json).decode(), 11, 4]
        )
        db.commit()
        new_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Access via HTTP request
    client.login('testuser', 'testpassword')
    response = client.get(f'/tutor/{new_id}')
    assert response.status_code == 200
    assert 'Python Basics' in response.text
    # Verify analysis data is present
    assert 'Variables' in response.text
    assert 'Completed' in response.text  # capitalized: the page's CSS always contains "completed"


def test_read_chat_with_null_usages_from_database(app: Flask, client: AppClient) -> None:
    """A chat whose stored usages contain nulls (written by an older bug) must
    still load rather than erroring out."""
    # Insert a chat with nulls in the usages, as the old code would have saved
    with app.app_context():
        db = get_db()
        chat_json = {
            "topic": "Corrupt usages",
            "mode": "guided",
            "messages": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi there"}
            ],
            "usages": [
                {
                    "completion_tokens": 12,
                    "prompt_tokens": 456,
                    "total_tokens": 468,
                    "completion_tokens_details": {
                        "accepted_prediction_tokens": None,
                        "audio_tokens": None,
                        "reasoning_tokens": None,
                        "rejected_prediction_tokens": None,
                    },
                    "prompt_tokens_details": {
                        "audio_tokens": None,
                        "cache_write_tokens": None,
                        "cached_tokens": None,
                    },
                }
            ],
        }
        db.execute(
            "INSERT INTO chats (chat_json, user_id, role_id) VALUES (?, ?, ?)",
            [msgspec.json.encode(chat_json).decode(), 11, 4]
        )
        db.commit()
        new_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Access via HTTP request
    client.login('testuser', 'testpassword')
    response = client.get(f'/tutor/{new_id}')
    assert response.status_code == 200
    assert 'Corrupt usages' in response.text
    assert 'Hello' in response.text


def test_fmt_analysis_valid() -> None:
    """Test fmt_analysis with valid analysis JSON."""
    analysis_json = '''{
        "summary": "Student is progressing well",
        "progress": [
            {"objective": "Variables", "status": "completed"},
            {"objective": "Functions", "status": "completed"},
            {"objective": "Loops", "status": "in progress"},
            {"objective": "Recursion", "status": "not started"}
        ]
    }'''
    result = fmt_analysis(analysis_json)
    assert "title='not started: 1&#13;in progress: 1&#13;completed: 2'" in str(result)


def test_fmt_analysis_invalid_json(app: Flask) -> None:
    """Test fmt_analysis with invalid JSON."""
    invalid_json = 'not valid json'
    with app.app_context():
        assert fmt_analysis(invalid_json) == "parse error"

    invalid_json = '{"summary": "test"}'
    with app.app_context():
        assert fmt_analysis(invalid_json) == "parse error"


def test_chat_save_and_retrieve(app: Flask, client: AppClient) -> None:
    """Test saving a ChatData object and retrieving it."""
    # Login to set up auth context
    client.login('testuser', 'testpassword')

    # Create and save a ChatData object
    original = ChatData(
        user_id=11,
        topic="Test Save and Retrieve",
        mode="inquiry",
        messages=[
            {"role": "system", "content": "You are a helpful tutor"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"}
        ]
    )

    # Insert into database
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO chats (chat_json, user_id, role_id) VALUES (?, ?, ?)",
            [msgspec.json.encode(original).decode(), 11, 4]
        )
        db.commit()
        new_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        original.id = new_id

    # Retrieve via HTTP request
    response = client.get(f'/tutor/{new_id}')
    assert response.status_code == 200
    assert 'Test Save and Retrieve' in response.text
    assert 'You are a helpful tutor' not in response.text
    assert 'Hello' in response.text
    assert 'Hi there' in response.text


def test_inquiry_chat_uses_selected_context(app: Flask, client: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An inquiry chat includes the selected context's prompt text."""
    _mock_llm(monkeypatch, _chunk('generated_msg', 'stop'))

    client.login('testuser', 'testpassword')
    response = client.get('/classes/switch/2')
    assert response.status_code == 302

    response = client.post('/tutor/new/inquiry', data={
        'topic': 'Understanding variables',
        'context': 'default2',
    })
    assert response.status_code == 302

    with app.app_context():
        db = get_db()
        row = db.execute("SELECT * FROM chats WHERE user_id=? ORDER BY id DESC LIMIT 1", [11]).fetchone()
    assert row is not None
    chat = msgspec.json.decode(row['chat_json'], type=ChatData)
    system_prompt = chat.messages[0]['content']
    assert 'Python2' in system_prompt
    assert 'details2' in system_prompt
    assert 'avoid2' in system_prompt
    assert 'Environment and tools' in system_prompt
    assert 'Terms and concepts to avoid' in system_prompt


def test_tutor_edit_form_escapes_config_in_script(app: Flask, instructor: AppClient) -> None:
    """Config values must not be able to break out of the edit form's script element."""
    payload = "</script><script>alert('xss')</script>"
    response = instructor.post('/instructor/config/table/guided_tutor/create', data={
        'name': f'name{payload}',
        'topic': f'topic{payload}',
        'context': f'context{payload}',
        'document_filename[]': f'filename{payload}',
        'document_text[]': f'text{payload}',
        'document_use_in[]': 'setup,chat',
        'objectives': f'objective{payload}',
        'questions[0]': f'question{payload}',
        'opening_message': f'opening{payload}',
    })
    assert response.status_code == 302

    with app.app_context():
        row = get_db().execute("SELECT id FROM config_items WHERE item_type='guided_tutor' ORDER BY id DESC").fetchone()

    response = instructor.get(f'/instructor/config/table/guided_tutor/edit/{row["id"]}')
    assert response.status_code == 200
    assert '<script>alert' not in response.text

    # The data is still present and intact
    match = re.search(r'const orig_tutor = (.*);  //', response.text)
    assert match
    data = msgspec.json.decode(match.group(1))
    assert data['topic'] == f'topic{payload}'
    assert data['documents'][0]['text'] == f'text{payload}'
    assert set(data['documents'][0]['use_in']) == {'setup', 'chat'}
    assert data['objectives'] == [{'name': f'objective{payload}', 'questions': [f'question{payload}']}]
    assert data['opening_message'] == f'opening{payload}'
