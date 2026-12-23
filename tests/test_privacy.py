# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import re
from importlib import resources
from unittest.mock import MagicMock

import pytest
from flask import Flask, url_for

from components.code_queries.data import gen_query_charts
from components.learning_contexts import contexts_config_table
from components.tutors.data import guided_tutor_config_table
from gened.app_data import Filters
from gened.data_deletion import delete_class_data, delete_user_data
from gened.db import get_db
from tests.conftest import AppClient


def verify_row_count(table: str, where_clause: str, params: list[str | int], expected_count: int, msg: str) -> None:
    """Helper to check number of matching rows in a table"""
    db = get_db()
    count = db.execute(f"SELECT COUNT(*) FROM {table} {where_clause}", params).fetchone()[0]
    assert count == expected_count, f"{msg}: expected {expected_count}, got {count}"


def test_delete_user_data_requires_confirmation(app: Flask, instructor: AppClient) -> None:
    """Test that user data deletion requires proper confirmation"""
    with app.app_context():
        user_id = get_db().execute("SELECT id FROM users WHERE auth_name='testuser'").fetchone()['id']

    # Test without confirmation
    response = instructor.post('/profile/delete_data', follow_redirects=True)
    assert response.status_code == 200
    assert b"Data deletion requires confirmation" in response.data

    # Test with wrong confirmation
    response = instructor.post('/profile/delete_data', data={'confirm_delete': 'WRONG'}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Data deletion requires confirmation" in response.data

    # Verify nothing was deleted
    with app.app_context():
        db = get_db()
        user = db.execute("SELECT auth_name FROM users WHERE id = ?", [user_id]).fetchone()
        assert user['auth_name'] == 'testuser'


def test_delete_user_data_full_process(app: Flask, instructor: AppClient) -> None:
    """Test complete user data deletion process"""
    with app.app_context():
        user_id = get_db().execute("SELECT id FROM users WHERE auth_name='testuser'").fetchone()['id']

    # Capture initial state
    with app.app_context():
        db = get_db()
        initial_queries = db.execute("SELECT * FROM code_queries WHERE user_id = ?", [user_id]).fetchall()
        initial_chats = db.execute("SELECT * FROM chats WHERE user_id = ?", [user_id]).fetchall()
        assert len(initial_queries) > 0, "Test data should include queries"
        assert len(initial_chats) > 0, "Test data should include chats"
        initial_query_ids = [row['id'] for row in initial_queries]
        initial_chat_ids = [row['id'] for row in initial_chats]

    # Perform deletion with proper confirmation
    response = instructor.post('/profile/delete_data', data={'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    assert response.location == "/profile/"  # redirect to profile because we have a user-created class
    response = instructor.get('/profile/')
    assert b"You must delete all classes you created before deleting your data." in response.data

    # Delete the classes so user deletion can proceed
    instructor.post('/instructor/class/delete', data={'class_id': 2, 'confirm_delete': 'DELETE'})
    instructor.get('/classes/switch/3')
    instructor.post('/instructor/class/delete', data={'class_id': 3, 'confirm_delete': 'DELETE'})
    instructor.get('/classes/switch/4')
    instructor.post('/instructor/class/delete', data={'class_id': 4, 'confirm_delete': 'DELETE'})

    # Perform deletion with proper confirmation
    response = instructor.post('/profile/delete_data', data={'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    assert response.location == "/auth/login"  # redirect to login because user was successfully deleted

    # Verify final state of all affected tables
    with app.app_context():
        db = get_db()

        # Check user account state
        user = db.execute("SELECT * FROM users WHERE id = ?", [user_id]).fetchone()
        assert user['full_name'] == '[deleted]'
        assert user['email'] == '[deleted]'
        assert user['auth_name'] == '[deleted]'
        assert user['query_tokens'] == 0
        assert user['last_class_id'] is None

        # Check roles
        verify_row_count(
            "roles", "WHERE user_id = ? AND active = 1", [user_id],
            0, "No roles should be active"
        )

        # Check auth entries removed
        verify_row_count(
            "auth_local", "WHERE user_id = ?", [user_id],
            0, "Local auth entry should be deleted"
        )
        verify_row_count(
            "auth_external", "WHERE user_id = ?", [user_id],
            0, "External auth entry should be deleted"
        )

        # Check queries anonymization
        query_list = ','.join('?' * len(initial_query_ids))  # for SQL IN clause
        queries = db.execute(f"SELECT * FROM code_queries WHERE id IN ({query_list})", initial_query_ids).fetchall()
        # Verify each query has been properly anonymized
        assert len(queries) == len(initial_query_ids), "All original queries should still exist"
        for query in queries:
            assert query['user_id'] == -1, f"Query {query['id']}: user_id should be -1"
            # NULL values should remain NULL
            if query['code'] is not None:
                assert query['code'] == '[deleted]', f"Query {query['id']}: non-NULL code should be '[deleted]'"
            if query['error'] is not None:
                assert query['error'] == '[deleted]', f"Query {query['id']}: non-NULL error should be '[deleted]'"
            # These fields should always be '[deleted]' or NULL as specified
            assert query['issue'] == '[deleted]', f"Query {query['id']}: issue should be '[deleted]'"
            assert query['context_name'] == '[deleted]', f"Query {query['id']}: context_name should be '[deleted]'"
            assert query['context_string_id'] is None, f"Query {query['id']}: context_string_id should be NULL"

        # Check chats anonymization
        chat_list = ','.join('?' * len(initial_chat_ids))  # for SQL IN clause
        chats = db.execute(f"SELECT * FROM chats WHERE id IN ({chat_list})", initial_chat_ids).fetchall()
        # Verify each chat has been properly anonymized
        assert len(chats) == len(initial_chat_ids), "All original chats should still exist"
        for chat in chats:
            assert chat['chat_json'] == '{}', "Chat JSON should be empty"


# (response_text before deletion, response_text after deletion)
RESPONSE_TEXT_CASES = [
    ('{"main": "SECRET"}', '{"main":"[deleted]"}'),
    ('{"insufficient": "SECRET", "main": "SECRET"}', '{"insufficient":"[deleted]","main":"[deleted]"}'),
    ('{"error": "SECRET"}', '{"error":"[deleted]"}'),
    ('SECRET (not JSON)', None),
    (None, None),
]


def _insert_response_cases(user_id: int, role_id: int) -> list[int]:
    """Insert one query per response text case and return their row IDs."""
    db = get_db()
    ids = []
    for response_text, _ in RESPONSE_TEXT_CASES:
        cur = db.execute(
            "INSERT INTO code_queries (issue, response_json, response_text, user_id, role_id) VALUES ('issue', '[\"SECRET\"]', ?, ?, ?)",
            [response_text, user_id, role_id]
        )
        assert cur.lastrowid is not None
        ids.append(cur.lastrowid)
    db.commit()
    return ids


def _check_response_cases(query_ids: list[int]) -> None:
    db = get_db()
    for query_id, (_, expected) in zip(query_ids, RESPONSE_TEXT_CASES, strict=True):
        row = db.execute("SELECT response_json, response_text FROM code_queries WHERE id=?", [query_id]).fetchone()
        assert row['response_json'] is None
        assert row['response_text'] == expected


@pytest.mark.parametrize("delete_by", ["user", "class"])
def test_deletion_removes_responses_but_keeps_outcomes(app: Flask, delete_by: str) -> None:
    """Response text is removed, while chart counts of query outcomes are unaffected."""
    with app.app_context():
        # user 13 has role 6 in class 2
        query_ids = _insert_response_cases(user_id=13, role_id=6)
        # move rows with invalid JSON out of the charts' date range, as the charts cannot process them
        get_db().execute("UPDATE code_queries SET query_time='2020-01-01' WHERE NOT json_valid(response_text)")
        charts_before = gen_query_charts(Filters())
        assert sum(charts_before[0].series['errors']) == 1
        assert sum(charts_before[0].series['insufficient']) == 1

        if delete_by == "user":
            delete_user_data(13)
        else:
            delete_class_data(2)

        _check_response_cases(query_ids)
        assert gen_query_charts(Filters()) == charts_before


def test_scrub_deleted_responses_migration(app: Flask) -> None:
    """The migration scrubs already-deleted queries only, and can safely be re-run."""
    script = resources.files('components.code_queries').joinpath(
        'migrations/20261223--code_queries--scrub-deleted-responses.sql'
    ).read_text(encoding='utf-8')

    with app.app_context():
        db = get_db()
        deleted_ids = _insert_response_cases(user_id=-1, role_id=6)
        others_sql = "SELECT * FROM code_queries WHERE user_id != -1 ORDER BY id"
        others_before = [tuple(row) for row in db.execute(others_sql).fetchall()]
        assert others_before

        for _ in range(2):
            db.executescript(script)
            _check_response_cases(deleted_ids)
            assert [tuple(row) for row in db.execute(others_sql).fetchall()] == others_before


def test_delete_user_data_unauthorized(app: Flask, client: AppClient) -> None:
    """Test unauthorized access to user data deletion"""
    # Test without login
    response = client.post('/profile/delete_data', data={'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    assert response.location.startswith('/auth/login?')

    # Verify nothing was deleted
    with app.app_context():
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE auth_name='testuser'").fetchone()
        assert user['full_name'] != '[deleted]'


def test_delete_class_requires_confirmation(app: Flask, instructor: AppClient) -> None:
    class_id = 2  # instructor client switches to class id 2, where it has instructor role

    # Test without confirmation
    response = instructor.post('/instructor/class/delete', data={'class_id': class_id}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Class deletion requires confirmation" in response.data

    # Test with wrong confirmation
    response = instructor.post('/instructor/class/delete', data={'class_id': class_id, 'confirm_delete': 'WRONG'}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Class deletion requires confirmation" in response.data

    # Verify nothing was deleted
    with app.app_context():
        db = get_db()

        # Check class state
        verify_row_count("classes", "WHERE id = ?", [class_id], 1, "Class should still exist")
        class_row = db.execute("SELECT * FROM classes WHERE id = ?", [class_id]).fetchone()
        assert class_row['name'] != '[deleted]'
        assert class_row['enabled'] == 1


def test_delete_class_full_process(app: Flask, instructor: AppClient) -> None:
    class_id = 2  # instructor client switches to class id 2, where it has instructor role

    # Capture initial state
    with app.app_context():
        db = get_db()
        initial_queries = db.execute("SELECT COUNT(*) FROM code_queries WHERE role_id IN (SELECT id FROM roles WHERE class_id = ?)",
[class_id]).fetchone()[0]
        initial_contexts = db.execute("SELECT COUNT(*) FROM config_items WHERE item_type=? AND class_id = ?", [contexts_config_table.name, class_id]).fetchone()[0]
        assert initial_queries > 0, "Test data should include queries"
        assert initial_contexts > 0, "Test data should include contexts"

    # Perform deletion with proper confirmation
    response = instructor.post('/instructor/class/delete', data={'class_id': class_id, 'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    assert response.location == "/profile/"

    # Verify final state of all affected tables
    with app.app_context():
        db = get_db()

        # Check class state
        class_row = db.execute("SELECT * FROM classes WHERE id = ?", [class_id]).fetchone()
        assert class_row['name'] == '[deleted]'
        assert class_row['enabled'] == 0

        # Check roles
        verify_row_count(
            "roles", "WHERE class_id = ? AND user_id != -1", [class_id],
            0, "All roles should be reassigned to deleted user"
        )
        verify_row_count(
            "roles", "WHERE class_id = ? AND active = 1", [class_id],
            0, "No roles should be active"
        )

        # Check class-specific tables
        verify_row_count(
            "classes_lti", "WHERE class_id = ?", [class_id],
            0, "LTI class entry should be deleted"
        )
        verify_row_count(
            "classes_user", "WHERE class_id = ?", [class_id],
            0, "User class entry should be deleted"
        )

        # Check queries anonymization
        queries = db.execute("""
            SELECT *
            FROM code_queries
            WHERE role_id IN (SELECT id FROM roles WHERE class_id = ?)
        """, [class_id]).fetchall()
        for query in queries:
            assert query['user_id'] == -1, "Queries should be anonymized"
            assert query['code'] in (None, '[deleted]'), "Query code should be deleted"
            assert query['error'] in (None, '[deleted]'), "Query error should be deleted"
            assert query['issue'] == '[deleted]', "Query issue should be deleted"
            assert query['context_name'] == '[deleted]', "Query context_name should be deleted"
            assert query['context_string_id'] is None, "Query context_string_id should be nulled"
            assert query['response_json'] is None, "Query response_json should be nulled"
            assert query['response_text'] == '{"main":"[deleted]"}', "Query response text should be deleted"

        # Check contexts anonymization
        contexts = db.execute("SELECT * FROM config_items WHERE item_type=? AND class_id = ?", [contexts_config_table.name, class_id]).fetchall()
        for context in contexts:
            assert context['name'].startswith('[deleted]'), "Context names should be anonymized"
            assert context['config'] == '{}', "Context configs should be emptied"

        # Check context string retention: strings shared with another class remain.
        remaining_strings = {
            row['id']
            for row in db.execute("SELECT id FROM context_strings WHERE id IN (1, 2)").fetchall()
        }
        assert remaining_strings == {1, 2}

        # Check user last_class_id updates
        verify_row_count(
            "users", "WHERE last_class_id = ?", [class_id],
            0, "No users should reference deleted class"
        )


def test_delete_class_clears_tutor_configs(app: Flask, instructor: AppClient) -> None:
    """Deleting a class clears its tutor configs but not those of other classes."""
    item_type = guided_tutor_config_table.name

    with app.app_context():
        db = get_db()
        for class_id in (2, 3):
            db.execute(
                "INSERT INTO config_items (class_id, item_type, name, class_order, available, config) VALUES (?, ?, ?, ?, ?, ?)",
                [class_id, item_type, 'my tutor', 0, '0001-01-01', '{"topic": "my topic"}'],
            )
        db.commit()

    response = instructor.post('/instructor/class/delete', data={'class_id': 2, 'confirm_delete': 'DELETE'})
    assert response.status_code == 302

    with app.app_context():
        rows = get_db().execute("SELECT * FROM config_items WHERE item_type=? ORDER BY class_id", [item_type]).fetchall()
        deleted, other = rows
        assert deleted['name'] == f"[deleted]{deleted['id']}"
        assert deleted['config'] == '{}'
        assert other['name'] == 'my tutor'
        assert other['config'] == '{"topic": "my topic"}'


def test_delete_class_unauthorized(app: Flask, client: AppClient) -> None:
    class_id = 2  # class id 2 does not have testuser2 as instructor role

    # Test without login
    response = client.post('/instructor/class/delete', data={'class_id': class_id, 'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    assert response.location.startswith('/auth/login?')

    # Test as non-instructor
    client.login('testuser2', 'testuser2password')

    response = client.post('/instructor/class/delete', data={'class_id': class_id, 'confirm_delete': 'DELETE'})
    assert response.status_code == 403
    assert "Access denied." in response.text

    # Verify nothing was deleted
    with app.app_context():
        verify_row_count("classes", "WHERE id = ? AND name != '[deleted]'", [class_id], 1, "Class should still exist")


def test_anonymize_user_unauthorized(client: AppClient) -> None:
    """Test unauthorized access to user anonymization"""
    # Test without login
    response = client.post('/profile/anonymize')
    assert response.status_code == 302
    assert response.location.startswith('/auth/login?')


def test_anonymize_user_provider_restrictions(app: Flask, client: AppClient) -> None:
    """Test provider restrictions for anonymization"""
    client.login('testuser', 'testpassword')

    with app.app_context():
        db = get_db()
        # Get original user data
        init_user = db.execute("SELECT * FROM users WHERE auth_name='testuser'").fetchone()

        # Force-set current user as LTI user
        db.execute("""
            UPDATE auth_external
            SET auth_provider = (SELECT id FROM auth_providers WHERE name = 'lti')
            WHERE user_id = (SELECT id FROM users WHERE auth_name = 'testuser')
        """)
        db.commit()

        response = client.post('/profile/anonymize', follow_redirects=True)
        assert response.status_code == 200
        assert b"Account anonymization is only available to external, non-LTI accounts" in response.data

        # Verify nothing was anonymized
        user = db.execute("SELECT * FROM users WHERE auth_name='testuser'").fetchone()
        assert user['full_name'] == init_user['full_name']
        assert user['email'] == init_user['email']


def test_anonymize_user_full_process(app: Flask, client: AppClient, mock_oauth_patch: MagicMock) -> None:
    """Test complete user anonymization process"""
    # Set up mock OAuth login
    with app.test_request_context():
        auth_url = url_for('oauth.auth', provider_name='google')

    # Perform OAuth login
    with client:
        response = client.get(auth_url)
        assert response.status_code == 302

    # Get initial state
    with app.app_context():
        db = get_db()
        initial_user = db.execute("SELECT * FROM users WHERE full_name=?", [mock_oauth_patch.test_user['name']]).fetchone()
        user_id = initial_user['id']
        initial_auth = db.execute("SELECT * FROM auth_external WHERE user_id = ?", [user_id]).fetchone()

        # Verify initial state
        assert not initial_auth['is_anon']  # This is the key state we're testing

    # Perform anonymization
    response = client.post('/profile/anonymize')
    assert response.status_code == 302
    assert response.location == "/profile/"

    # Verify final state
    with app.app_context():
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id = ?", [user_id]).fetchone()
        auth = db.execute("SELECT * FROM auth_external WHERE user_id = ?", [user_id]).fetchone()

        # Check user record
        assert user['full_name'] != initial_user['full_name']
        # Anonymous usernames are three capitalized words concatenated
        assert re.match(r"^(?:[A-Z][a-z]+){3}$", user['full_name'])
        assert user['email'] is None
        assert user['auth_name'] is None

        # Check external auth set to anonymous
        assert auth['is_anon'] == 1

        # Verify other data remains intact
        assert user['id'] == initial_user['id']
        assert user['auth_provider'] == initial_user['auth_provider']
        assert user['is_admin'] == initial_user['is_admin']
        assert user['is_tester'] == initial_user['is_tester']
        assert user['query_tokens'] == initial_user['query_tokens']
        assert user['last_class_id'] == initial_user['last_class_id']
