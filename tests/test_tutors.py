# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests for tutors component serialization and data models."""

import re
from collections.abc import AsyncGenerator
from typing import Any

import msgspec
import pytest
from flask import Flask
from werkzeug.datastructures import ImmutableMultiDict

from components.tutors.data import fmt_analysis
from components.tutors.data_types import (
    ChatData,
    ContextDocument,
    GuidedAnalysis,
    GuidedObjectiveProgress,
    LearningObjective,
    TutorConfig,
)
from gened.db import get_db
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


def test_read_chat_from_database(client: AppClient) -> None:
    """Test reading chat data from the database via HTTP request."""
    # Login to set up auth context
    client.login('testuser', 'testpassword')
    # Chat ID 1 exists in test_data.sql
    # Access it via the chat interface
    response = client.get('/tutor/1')
    assert response.status_code == 200
    # Verify the chat content is rendered
    assert 'topic1' in response.text
    assert 'user_msg_1' in response.text
    assert 'assistant_msg_1' in response.text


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

    # Any LLM call here would raise an exception (the OpenAI mock doesn't support streaming).
    response = client.post('/tutor/post_message.sse', data={'id': chat_id, 'message': 'new_user_msg'})
    assert response.status_code == 403

    with app.app_context():
        row = get_db().execute("SELECT chat_json FROM chats WHERE id=?", [chat_id]).fetchone()
    assert 'new_user_msg' not in row['chat_json']


def test_post_message_by_owner(app: Flask, instructor: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A chat's owner can post to it from its class."""
    async def mock_chat_round(*_args: Any) -> AsyncGenerator[str, None]:
        yield 'mock response'

    monkeypatch.setattr("components.tutors.chat.stream_chat_round", mock_chat_round)

    response = instructor.post('/tutor/post_message.sse', data={'id': 1, 'message': 'new_user_msg'})
    assert response.status_code == 200
    assert response.text == 'mock response'

    with app.app_context():
        row = get_db().execute("SELECT chat_json FROM chats WHERE id=1").fetchone()
    assert 'new_user_msg' in row['chat_json']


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
    assert 'completed' in response.text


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
    # Should contain tags for each status
    result_str = str(result)
    assert "tag" in result_str
    # Should not contain "parse error"
    assert "parse error" not in result_str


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
    # The chat is saved before the first LLM round, so skip the LLM call.
    monkeypatch.setattr("components.tutors.chat.run_chat_round", lambda *_args, **_kwargs: None)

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
