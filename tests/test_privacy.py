# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import re

import pytest
from flask import Flask

from components.code_queries.data import gen_query_charts
from components.learning_contexts import contexts_config_table
from components.tutors.data import guided_tutor_config_table
from gened.app_data import Filters
from gened.auth import AUTH_SESSION_KEY, LoginData, ext_login_update_or_create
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
        # testuser is a local user; add an external auth entry to check that it is deleted
        db.execute("INSERT INTO auth_external (user_id, auth_provider, ext_id) VALUES (?, 2, 'ext_id')", [user_id])
        db.commit()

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

        # Check roles (which are reassigned to the deleted user, -1)
        verify_row_count(
            "roles", "WHERE user_id IN (?, -1) AND active = 1", [user_id],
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
            assert chat['user_id'] == -1, f"Chat {chat['id']}: user_id should be -1"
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


def test_delete_user_ends_other_sessions(app: Flask) -> None:
    """Deleting an account logs the user out everywhere, not just in the session that requested it."""
    clients = [AppClient(app.test_client()) for _ in range(2)]
    for client in clients:
        client.login('testinstructor', 'testinstructorpassword')
        assert client.get('/profile/').status_code == 200

    response = clients[0].post('/profile/delete_data', data={'confirm_delete': 'DELETE'})
    assert response.status_code == 302
    with app.app_context():
        verify_row_count("users", "WHERE id = 13 AND delete_status = 'deleted'", [], 1, "User should be deleted")

    for client in clients:
        response = client.get('/profile/')
        assert response.status_code == 302
        assert response.location.startswith('/auth/login?')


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

        # Check chats anonymization (chats 1 and 2 are in class 2)
        verify_row_count(
            "chats", "WHERE id IN (1, 2) AND user_id = -1 AND chat_json = '{}'", [],
            2, "Chats should be anonymized"
        )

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

        # Not available to a local user
        response = client.post('/profile/anonymize', follow_redirects=True)
        assert response.status_code == 200
        assert b"Account anonymization is only available to external, non-LTI accounts" in response.data

        # Nor to an LTI user
        db.execute("INSERT INTO auth_external (user_id, auth_provider, ext_id) VALUES (?, 2, 'ext_id')", [init_user['id']])
        db.commit()
        response = client.post('/profile/anonymize', follow_redirects=True)
        assert response.status_code == 200
        assert b"Account anonymization is only available to external, non-LTI accounts" in response.data

        # Verify nothing was anonymized
        user = db.execute("SELECT * FROM users WHERE auth_name='testuser'").fetchone()
        assert user['full_name'] == init_user['full_name']
        assert user['email'] == init_user['email']


def test_anonymize_user_full_process(app: Flask, client: AppClient) -> None:
    """Test complete user anonymization process"""
    # Create an external user with a value in every personal info column
    with app.app_context():
        initial_user = ext_login_update_or_create('github', LoginData(
            ext_id='54321', full_name='Test User', email='test@example.com', auth_name='octotest',
        ))
        user_id = initial_user['id']
        initial_auth = get_db().execute("SELECT * FROM auth_external WHERE user_id = ?", [user_id]).fetchone()

        # Verify initial state
        assert initial_user['full_name'] == 'Test User'
        assert initial_user['email'] == 'test@example.com'
        assert initial_user['auth_name'] == 'octotest'
        assert not initial_auth['is_anon']

    # Log in as that user
    with client.session_transaction() as sess:
        sess[AUTH_SESSION_KEY] = {'user_id': user_id}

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


def _add_custom_model(owner_id: int) -> int:
    db = get_db()
    cur = db.execute("INSERT INTO models (provider_id, shortname, model, active, owner_id) VALUES (1, 'custom', 'custom', 1, ?)", [owner_id])
    assert cur.lastrowid is not None
    return cur.lastrowid


def test_delete_creator_preserves_others_data(app: Flask, instructor: AppClient) -> None:
    """Deleting a class creator removes their data but leaves the class and other users' data intact."""
    with app.app_context():
        db = get_db()
        # Class 2 was created by testuser (11) and has other users (12, 13).
        model_id = _add_custom_model(11)
        db.execute("UPDATE classes_user SET model_id=?, link_reg_expires='9999-12-31' WHERE class_id=2", [model_id])
        db.commit()
        # Exclude the deleted user's own rows by role, as those rows are kept but reassigned to user -1.
        own_roles = [row['id'] for row in db.execute("SELECT id FROM roles WHERE user_id=11")]
        role_ids = ",".join(str(role_id) for role_id in own_roles)
        queries = [
            f"SELECT * FROM code_queries WHERE role_id NOT IN ({role_ids}) ORDER BY id",
            f"SELECT * FROM chats WHERE role_id NOT IN ({role_ids}) ORDER BY id",
            f"SELECT * FROM roles WHERE id NOT IN ({role_ids}) ORDER BY id",
            "SELECT * FROM config_items WHERE class_id=2 ORDER BY id",
        ]
        before = [[tuple(row) for row in db.execute(sql)] for sql in queries]
        assert all(before)

    page = instructor.get('/profile/')
    assert "will stop working" in page.text

    response = instructor.post('/profile/delete_data', data={'confirm_delete': 'DELETE'})
    assert response.location == "/auth/login"

    with app.app_context():
        db = get_db()
        after = [[tuple(row) for row in db.execute(sql)] for sql in queries]
        assert after == before

        class_row = db.execute("SELECT * FROM classes WHERE id=2").fetchone()
        assert class_row['name'] == 'USER001'
        assert class_row['enabled']

        user_class = db.execute("SELECT * FROM classes_user WHERE class_id=2").fetchone()
        assert user_class['creator_user_id'] == -1
        assert not user_class['llm_api_key']
        assert str(user_class['link_reg_expires']) == '0001-01-01'
        assert user_class['link_key'] == 'v1.reg_disabled'  # link still works for existing users
        verify_row_count("models", "WHERE id=?", [model_id], 0, "Custom model should be deleted")
        model = db.execute("SELECT scope FROM models WHERE id=?", [user_class['model_id']]).fetchone()
        assert model['scope'] == 'system'

        # Classes 3 and 4 had no other users, so they are closed.
        for class_id in (3, 4):
            closed = db.execute("SELECT * FROM classes WHERE id=?", [class_id]).fetchone()
            assert closed['name'] == '[deleted]'
            assert not closed['enabled']
            verify_row_count("classes_user", "WHERE class_id=?", [class_id], 0, "User class entry should be deleted")
            verify_row_count("config_items", "WHERE class_id=? AND config != '{}'", [class_id], 0, "Configs should be cleared")

        # Another class's creator is unaffected.
        verify_row_count("classes_user", "WHERE creator_user_id=15 AND llm_api_key='nope'", [], 4, "Other creators' classes should be unchanged")


def test_remaining_user_after_creator_deleted(app: Flask, client: AppClient) -> None:
    """A user remaining in a class whose creator was deleted can view their data but not submit queries."""
    with app.app_context():
        delete_user_data(11)

    client.login('testinstructor', 'testinstructorpassword')
    client.get('/classes/switch/2')
    assert 'USER001' in client.get('/profile/').text
    assert 'issue11' in client.get('/profile/data/').text
    assert client.get('/help/view/5').status_code == 200

    response = client.post('/help/request', data={'code': 'x', 'error': 'x', 'issue': 'new issue'})
    assert response.status_code != 302
    with app.app_context():
        verify_row_count("code_queries", "WHERE issue='new issue'", [], 0, "No query should be recorded")


def test_custom_model_used_in_another_users_class(app: Flask) -> None:
    """An owner of a custom model can be deleted even if a class they did not create uses it."""
    with app.app_context():
        db = get_db()
        model_id = _add_custom_model(12)
        db.execute("UPDATE classes_user SET model_id=? WHERE class_id=6", [model_id])
        db.commit()

        delete_user_data(12)

        row = db.execute("SELECT * FROM classes_user WHERE class_id=6").fetchone()
        assert row['model_id'] != model_id
        assert row['creator_user_id'] == 15
        assert not row['llm_api_key']  # must not be sent to the new model's provider


@pytest.mark.parametrize(('class_id', 'user_ids'), [
    (1, [23, 21, 22]),  # LTI class; instructor deleted first, student last
    (1, [21, 22, 23]),  # LTI class; instructor last
    (2, [11, 12, 13]),  # user-created class; creator first
    (2, [13, 12, 11]),  # user-created class; creator last
])
def test_class_closed_when_last_user_deleted(app: Flask, class_id: int, user_ids: list[int]) -> None:
    """A class stays in place until its last user is deleted, regardless of class type or roles."""
    link_table = 'classes_lti' if class_id == 1 else 'classes_user'
    with app.app_context():
        db = get_db()
        # Deactivated users still count as users.
        db.execute("UPDATE roles SET active=0 WHERE class_id=? AND user_id=?", [class_id, user_ids[-1]])
        db.commit()
        name = db.execute("SELECT name FROM classes WHERE id=?", [class_id]).fetchone()['name']

        for user_id in user_ids[:-1]:
            delete_user_data(user_id)
            verify_row_count("classes", "WHERE id=? AND name=? AND enabled", [class_id, name], 1, "Class should remain")
            verify_row_count("config_items", "WHERE class_id=? AND config='{}'", [class_id], 0, "Configs should remain")
            verify_row_count(link_table, "WHERE class_id=?", [class_id], 1, "Class link should remain")

        delete_user_data(user_ids[-1])
        verify_row_count("classes", "WHERE id=? AND name='[deleted]' AND NOT enabled", [class_id], 1, "Class should be closed")
        verify_row_count("config_items", "WHERE class_id=? AND config != '{}'", [class_id], 0, "Configs should be cleared")
        verify_row_count(link_table, "WHERE class_id=?", [class_id], 0, "Class link should be deleted")


def test_failed_deletion_changes_nothing(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    """User and class deletion are each a single transaction."""
    def fail(_class_id: int) -> None:
        raise RuntimeError

    monkeypatch.setattr("gened.data_deletion.close_class", fail)
    with app.app_context():
        db = get_db()
        before = list(db.iterdump())
        for func, item_id in ((delete_user_data, 11), (delete_class_data, 2)):
            with pytest.raises(RuntimeError):
                func(item_id)
            db.rollback()
            assert list(db.iterdump()) == before


def _make_all_inactive() -> None:
    db = get_db()
    old = '2010-01-01 00:00:00'
    db.execute("UPDATE users SET created=?", [old])
    db.execute("UPDATE roles SET created=?", [old])
    db.execute("UPDATE classes_user SET created=?", [old])
    db.execute("UPDATE code_queries SET query_time=?", [old])
    db.execute("UPDATE chats SET chat_started=?", [old])


def test_prune_users(app: Flask, client: AppClient) -> None:
    """Pruning deletes inactive users, including class creators, and skips anyone who is not a candidate."""
    with app.app_context():
        db = get_db()
        _make_all_inactive()
        db.execute("UPDATE users SET delete_status='whitelisted' WHERE id=14")
        # student activity in LTI class 1 also keeps its instructor (23) active
        db.execute("UPDATE code_queries SET query_time=CURRENT_TIMESTAMP WHERE id=1")
        db.commit()

    client.login('testadmin', 'testadminpassword')
    page = client.get('/admin/pruning/')
    assert page.status_code == 200
    assert "last activity in own classes" in page.text

    # Includes active (21, 23), whitelisted (14), admin (12), and non-existent (999) users
    user_ids = [11, 12, 13, 14, 15, 21, 22, 23, 999]
    client.post('/admin/pruning/delete/', data={'confirm_delete': 'DELETE', 'user_ids': user_ids})

    with app.app_context():
        deleted = {row['id'] for row in get_db().execute("SELECT id FROM users WHERE delete_status='deleted'")}
        assert deleted == {11, 13, 15, 22}
        # admin is still in class 2, so it remains; classes 6-9 had no users besides their creator
        verify_row_count("classes", "WHERE id=2 AND name='USER001'", [], 1, "Class with a user should remain")
        verify_row_count("classes", "WHERE id IN (6, 7, 8, 9) AND name='[deleted]'", [], 4, "Empty classes should be closed")
