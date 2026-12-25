# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

"""Tests for gened.app_data, focusing on the _get_data_row() access control logic.

These tests exercise _get_data_row() through the existing /help/view/<id> route,
which calls queries_data_source.get_row() → _get_data_row() internally.

The test data has these relevant users:
  user 11 (testuser):       password=testpassword,       instructor in class 2 (role 4)
  user 12 (testadmin):      password=testadminpassword,   admin, student in class 2 (role 5)
  user 13 (testinstructor): password=testinstructorpassword, student in class 2 (role 6)

code_queries relevant to these tests:
  id=5: user_id=13 (testinstructor), role_id=6 → class_id=2
  id=8: user_id=11 (testuser),       role_id=4 → class_id=2
  id=1: user_id=21 (ltiuser1),       role_id=1 → class_id=1
"""

from tests.conftest import AppClient


def test_owner_views_own_query(client: AppClient) -> None:
    """Row owner can access their own data via the help view route."""
    # testuser is also an instructor in the query's class, so don't switch to it:
    # with no current class, only ownership grants access.
    client.login("testuser", "testpassword")
    response = client.get("/help/view/8")

    assert response.status_code == 200
    assert "code21" in response.text
    assert "Context:" in response.text
    assert "<p>ctx1:</p>" in response.text  # in the recent queries sidebar


def test_instructor_views_student_query_in_same_class(instructor: AppClient) -> None:
    """Instructor can view a student's query in their class."""
    response = instructor.get("/help/view/5")

    assert response.status_code == 200
    assert "code11" in response.text


def test_admin_views_any_query(client: AppClient) -> None:
    """Admin can view any user's query regardless of class."""
    client.login("testadmin", "testadminpassword")
    response = client.get("/help/view/1")

    assert response.status_code == 200
    assert "code01" in response.text


def test_student_cannot_view_other_student_query_in_same_class(
    client: AppClient,
) -> None:
    """Student cannot view another student's query in the same class."""
    client.login("testinstructor", "testinstructorpassword")
    client.get("/classes/switch/2")
    response = client.get("/help/view/8")

    assert response.status_code == 400
    assert "Invalid id" in response.text


def test_student_cannot_view_query_from_different_class(client: AppClient) -> None:
    """Student cannot view a query from a different class."""
    client.login("testinstructor", "testinstructorpassword")
    client.get("/classes/switch/2")
    response = client.get("/help/view/1")

    assert response.status_code == 400
    assert "Invalid id" in response.text


def test_nonexistent_query_returns_error(client: AppClient) -> None:
    """Accessing a non-existent query returns an error."""
    client.login("testuser", "testpassword")
    response = client.get("/help/view/99999")

    assert response.status_code == 400
    assert "Invalid id" in response.text


def test_user_with_no_class_cannot_view_others_query(client: AppClient) -> None:
    """A user with no current class cannot view another user's query."""
    client.login("testuser2", "testuser2password")  # has no role in any class
    response = client.get("/help/view/8")

    assert response.status_code == 400
    assert "Invalid id" in response.text


def test_instructor_cannot_view_query_from_different_class(instructor: AppClient) -> None:
    """An instructor in one class cannot view a query from another class."""
    response = instructor.get("/help/view/1")

    assert response.status_code == 400
    assert "Invalid id" in response.text
