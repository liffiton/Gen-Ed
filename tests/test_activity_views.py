# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from datetime import datetime, timedelta

from flask import Flask

from gened.admin.pruning import get_candidates
from gened.db import get_db
from gened.db_admin import _user_activity_view_sql

# users whose reported last_activity disagrees with the latest of their own
# per-source times (any such row means the view is under-reporting activity)
LAST_ACTIVITY_INVARIANT = """
    SELECT id FROM v_user_activity
    WHERE last_activity != MAX(
        IFNULL(created, ''), IFNULL(last_query_time, ''),
        IFNULL(last_role_created_time, ''), IFNULL(last_class_created_time, ''),
        IFNULL(last_class_activity_time, ''))
"""


def test_v_user_items_content(app: Flask) -> None:
    """Verify that v_user_items correctly aggregates activity from multiple tables."""
    with app.app_context():
        db = get_db()

        # Check overall count (based on test_data.sql)
        # code_queries: 10 rows
        # chats: 3 rows
        # total: 13 rows
        count = db.execute("SELECT COUNT(*) FROM v_user_items").fetchone()[0]
        assert count == 13

        # Check specific entry from code_queries (id=1, user_id=21, role_id=1)
        row = db.execute("SELECT * FROM v_user_items WHERE component='code_queries' AND user_id=21 AND role_id=1").fetchone()
        assert row is not None

        # Check specific entry from chats (id=1, user_id=11, role_id=4)
        row = db.execute("SELECT * FROM v_user_items WHERE component='chats' AND user_id=11 AND role_id=4").fetchone()
        assert row is not None


def test_v_user_activity_aggregation(app: Flask) -> None:
    """Verify that v_user_activity correctly identifies the last activity for a user."""
    with app.app_context():
        db = get_db()

        # testuser (id=11) has:
        # - created: [now]
        # - role created: [now]
        # - class created: [now]
        # - query (id=8, 9): [now]
        # - chat (id=1): [now]

        # Let's set some specific historical dates to verify aggregation
        # We'll make everything old except one query
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=11")
        db.execute("UPDATE roles SET created='2020-01-02 00:00:00' WHERE user_id=11")
        db.execute("UPDATE classes_user SET created='2020-01-03 00:00:00' WHERE creator_user_id=11")
        # (for all users, as others' activity in this user's classes also counts)
        db.execute("UPDATE code_queries SET query_time='2020-01-04 00:00:00'")
        db.execute("UPDATE chats SET chat_started='2020-01-05 00:00:00'")

        # Now set one activity to be the latest
        latest_time = '2024-01-01 12:00:00'
        db.execute("UPDATE code_queries SET query_time=? WHERE id=8", [latest_time])
        db.commit()

        row = db.execute("SELECT * FROM v_user_activity WHERE id=11").fetchone()
        assert row['created'] == '2020-01-01 00:00:00'
        assert row['last_role_created_time'] == '2020-01-02 00:00:00'
        assert row['last_class_created_time'] == '2020-01-03 00:00:00'
        assert row['last_query_time'] == latest_time
        assert row['last_activity'] == latest_time


def test_v_user_activity_last_activity_is_latest(app: Flask) -> None:
    """Verify last_activity is the latest time across all of a user's sources."""
    with app.app_context():
        db = get_db()

        # testuser (id=11): every source at a distinct time, several rows each,
        # and the overall latest activity in a different component than the rest.
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=11")
        for class_id, created in [(2, '2020-02-01 00:00:00'), (3, '2020-03-01 00:00:00'), (4, '2020-04-01 00:00:00')]:
            db.execute("UPDATE roles SET created=? WHERE user_id=11 AND class_id=?", [created, class_id])
            db.execute(
                "UPDATE classes_user SET created=? WHERE class_id=? AND creator_user_id=11",
                [created, class_id],
            )
        # others' activity in this user's classes also counts, so make it older
        db.execute("UPDATE code_queries SET query_time='2020-05-01 00:00:00' WHERE user_id != 11")
        db.execute("UPDATE chats SET chat_started='2020-05-01 00:00:00' WHERE user_id != 11")
        db.execute("UPDATE code_queries SET query_time='2021-01-01 00:00:00' WHERE user_id=11 AND id=8")
        db.execute("UPDATE code_queries SET query_time='2021-02-01 00:00:00' WHERE user_id=11 AND id=9")
        db.execute("UPDATE chats SET chat_started='2022-01-01 00:00:00' WHERE user_id=11")
        db.commit()

        row = db.execute("SELECT * FROM v_user_activity WHERE id=11").fetchone()
        assert row['created'] == '2020-01-01 00:00:00'
        assert row['last_role_created_time'] == '2020-04-01 00:00:00'
        assert row['last_class_created_time'] == '2020-04-01 00:00:00'
        # last_query_time covers every component, not just queries
        assert row['last_query_time'] == '2022-01-01 00:00:00'
        assert row['last_activity'] == '2022-01-01 00:00:00'

        # last_activity must agree with the per-source times it is built from
        assert db.execute(LAST_ACTIVITY_INVARIANT).fetchall() == []


def test_v_user_activity_last_activity_matches_sources(app: Flask) -> None:
    """Verify last_activity handles users with no activity, and stays consistent."""
    with app.app_context():
        db = get_db()

        # a user with no activity of any kind: only their account creation time
        # (children first: code_queries and chats reference roles)
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=22")
        db.execute("DELETE FROM code_queries WHERE user_id=22")
        db.execute("DELETE FROM chats WHERE user_id=22")
        db.execute("DELETE FROM roles WHERE user_id=22")
        db.execute("DELETE FROM classes_user WHERE creator_user_id=22")
        # User 11 has distinct timestamps across all sources
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=11")
        db.execute("UPDATE roles SET created='2020-02-01 00:00:00' WHERE user_id=11")
        db.execute("UPDATE classes_user SET created='2020-03-01 00:00:00' WHERE creator_user_id=11")
        db.execute("UPDATE code_queries SET query_time='2021-01-01 00:00:00' WHERE user_id=11")
        db.execute("UPDATE chats SET chat_started='2022-01-01 00:00:00' WHERE user_id=11")

        # a user whose only recorded activity beyond account creation is a chat
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=14")
        db.execute("UPDATE chats SET chat_started='2022-06-01 00:00:00' WHERE user_id=14")
        db.commit()

        only_creation = db.execute("SELECT * FROM v_user_activity WHERE id=22").fetchone()
        assert only_creation['last_role_created_time'] is None
        assert only_creation['last_class_created_time'] is None
        assert only_creation['last_query_time'] is None
        assert only_creation['last_activity'] == '2020-01-01 00:00:00'

        chat_only = db.execute("SELECT * FROM v_user_activity WHERE id=14").fetchone()
        assert chat_only['last_activity'] == '2022-06-01 00:00:00'

        # and the invariant holds for every user, not just the ones set up above
        assert db.execute(LAST_ACTIVITY_INVARIANT).fetchall() == []


def test_v_user_activity_single_component(app: Flask) -> None:
    """Verify one activity component still produces one row per eligible user."""
    with app.app_context():
        db = get_db()

        db.execute("DROP VIEW v_user_activity")
        db.execute(_user_activity_view_sql([("code_queries", "query_time")]))

        # test_data.sql users 11, 13, 14, 15, 21, 22, 23 qualify
        # (12 is an admin; -1 is the deleted-user placeholder)
        count = db.execute("SELECT COUNT(*) FROM v_user_activity").fetchone()[0]
        assert count == 7

        # Pin user 11's timestamps so their latest activity is predictable.
        db.execute("UPDATE users SET created='2020-01-01 00:00:00' WHERE id=11")
        db.execute("UPDATE roles SET created='2020-02-01 00:00:00' WHERE user_id=11")
        db.execute("UPDATE classes_user SET created='2020-03-01 00:00:00' WHERE creator_user_id=11")
        db.execute("UPDATE code_queries SET query_time='2021-01-01 00:00:00'")
        row = db.execute("SELECT * FROM v_user_activity WHERE id=11").fetchone()
        assert row is not None
        assert row['created'] == '2020-01-01 00:00:00'
        assert row['last_query_time'] == '2021-01-01 00:00:00'
        assert row['last_activity'] == '2021-01-01 00:00:00'


def test_pruning_candidates_logic(app: Flask) -> None:
    """Verify that pruning correctly identifies candidates based on retention time."""
    with app.app_context():
        db = get_db()
        retention_days = app.config['RETENTION_TIME_DAYS']

        # Set a user's activity to be just outside the retention period
        cutoff_date = (datetime.now() - timedelta(days=retention_days + 1)).strftime('%Y-%m-%d %H:%M:%S')

        # User 14 (testuser2) - make them old
        db.execute("UPDATE users SET created='2010-01-01 00:00:00' WHERE id=14")
        db.execute("UPDATE chats SET chat_started=? WHERE user_id=14", [cutoff_date])

        # User 22 (ltiuser2) - make them new (should not be a candidate)
        now_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        db.execute("UPDATE users SET created=? WHERE id=22", [now_date])
        db.execute("UPDATE code_queries SET query_time=? WHERE user_id=22", [now_date])

        db.commit()

        candidates, _num_candidates = get_candidates()

        candidate_ids = [row['id'] for row in candidates if not row['whitelist?']]
        assert 14 in candidate_ids
        assert 22 not in candidate_ids


def test_v_user_activity_class_activity(app: Flask) -> None:
    """Verify activity in a class counts for its creator and active instructors, but not its students."""
    with app.app_context():
        db = get_db()
        old, new = '2020-01-01 00:00:00', '2024-01-01 00:00:00'
        db.execute("UPDATE code_queries SET query_time=?", [old])
        db.execute("UPDATE chats SET chat_started=?", [old])
        db.execute("UPDATE code_queries SET query_time=? WHERE id=1", [new])  # user 21 in LTI class 1
        db.execute("UPDATE chats SET chat_started=? WHERE id=2", [new])       # user 12 in class 2

        def class_activity(user_id: int) -> str | None:
            row = db.execute("SELECT last_class_activity_time AS t FROM v_user_activity WHERE id=?", [user_id]).fetchone()
            assert row['t'] is None or isinstance(row['t'], str)
            return row['t']

        assert class_activity(23) == new   # LTI instructor
        assert class_activity(11) == new   # creator
        assert class_activity(22) is None  # student in class 1
        assert class_activity(13) is None  # student in class 2
        assert class_activity(15) is None  # creator of classes with no activity

        # A deactivated instructor no longer counts, but a creator always does.
        db.execute("UPDATE roles SET active=0 WHERE user_id IN (11, 23)")
        assert class_activity(23) is None
        assert class_activity(11) == new
