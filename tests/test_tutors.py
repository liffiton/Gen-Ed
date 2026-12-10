# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests for tutors component serialization and data models."""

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


def _latest_chat(app: Flask, user_id: int) -> ChatData:
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT * FROM chats WHERE user_id=? ORDER BY id DESC LIMIT 1", [user_id]).fetchone()
    assert row is not None
    return msgspec.json.decode(row['chat_json'], type=ChatData)


def test_study_guide_form_shown(client: AppClient) -> None:
    """The new chat page offers the study guide form, with the context chooser."""
    client.login('testuser', 'testpassword')
    client.get('/classes/switch/2')

    response = client.get('/tutor/new')
    assert response.status_code == 200
    assert 'Study Guide' in response.text
    assert 'name="learning_goal"' in response.text


def test_study_guide_uses_selected_context(app: Flask, client: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A study guide chat includes the goal and the selected context's prompt text."""
    # The chat is saved before the first LLM round, so skip the LLM call.
    monkeypatch.setattr("components.tutors.chat.run_chat_round", lambda *_args, **_kwargs: None)

    client.login('testuser', 'testpassword')
    response = client.get('/classes/switch/2')
    assert response.status_code == 302

    response = client.post('/tutor/new/study-guide', data={
        'topic': 'Recursion',
        'learning_goal': 'Trace recursive functions by hand',
        'context': 'default2',
    })
    assert response.status_code == 302

    chat = _latest_chat(app, 11)
    assert chat.mode == "study_guide"
    assert chat.topic == 'Recursion'
    assert chat.context_name == 'default2'
    system_prompt = chat.messages[0]['content']
    assert 'Trace recursive functions by hand' in system_prompt
    assert 'Python2' in system_prompt
    assert 'details2' in system_prompt
    assert 'avoid2' in system_prompt


def test_study_guide_without_context(app: Flask, client: AppClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A study guide chat works with no context selected."""
    monkeypatch.setattr("components.tutors.chat.run_chat_round", lambda *_args, **_kwargs: None)

    client.login('testuser', 'testpassword')
    client.get('/classes/switch/2')

    response = client.post('/tutor/new/study-guide', data={
        'topic': 'Loops',
        'learning_goal': 'Write a for loop',
    })
    assert response.status_code == 302

    chat = _latest_chat(app, 11)
    assert chat.mode == "study_guide"
    assert chat.context_name is None
    assert '<context>' not in chat.messages[0]['content']


@pytest.mark.parametrize(('data', 'status'), [
    ({'topic': 'Loops', 'learning_goal': ''}, 400),
    ({'topic': '', 'learning_goal': 'Write a for loop'}, 400),
    ({'topic': 'Loops', 'learning_goal': 'Write a for loop', 'context': 'no_such_context'}, 400),
])
def test_study_guide_invalid_input(client: AppClient, monkeypatch: pytest.MonkeyPatch, data: dict[str, str], status: int) -> None:
    """Missing fields or an unknown context are rejected without creating a chat."""
    monkeypatch.setattr("components.tutors.chat.run_chat_round", lambda *_args, **_kwargs: None)

    client.login('testuser', 'testpassword')
    client.get('/classes/switch/2')

    response = client.post('/tutor/new/study-guide', data=data)
    assert response.status_code == status
