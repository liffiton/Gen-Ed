# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Test the framework's handling of components, using made-up components.

See test_component_boundaries.py for checks of the actual components.
"""

from pathlib import Path

import pytest
from flask import Flask

from components.learning_contexts import contexts_config_table
from gened.access import RequireComponent, check_access
from gened.class_config.types import ConfigShareLink
from gened.component_registry import MissingDependencyError, register_component
from gened.components import GenEdComponent, UnknownFeatureError
from tests.conftest import make_test_builder


def _make_component(
    name: str = 'test',
    *,
    dependencies: tuple[str, ...] = (),
    share_link_key: str | None = None,
) -> GenEdComponent:
    share_links = () if share_link_key is None else (
        ConfigShareLink(
            table=contexts_config_table,
            key=share_link_key,
            label='Test link',
            endpoint='helper.help_form',
            item_name_arg='ctx_name',
        ),
    )
    return GenEdComponent(
        package='test',
        name=name,
        display_name='Test',
        description='',
        dependencies=dependencies,
        share_links=share_links,
        availability_requirements=(),
    )


def test_missing_dependency_prevents_startup(tmp_path: Path) -> None:
    builder = make_test_builder(tmp_path)
    # must not fail yet: dependencies may be registered later
    builder.add_component(_make_component('a', dependencies=('b', )))
    with pytest.raises(MissingDependencyError, match="'a' requires 'b'"):
        builder.build()


def test_unknown_feature_raises(app: Flask) -> None:
    """ A feature its component does not list (e.g., a typo) must not silently count as enabled. """
    with app.test_request_context():
        register_component(_make_component())
        with pytest.raises(UnknownFeatureError, match="'typo'"):
            check_access(RequireComponent('test', feature='typo'))


def test_share_link_key_duplicate_rejected(app: Flask) -> None:
    """ Share link keys must be globally unique across registered components. """
    with app.app_context():
        register_component(_make_component('a', share_link_key='dup_test_key'))
        with pytest.raises(AssertionError, match='duplicate share link key'):
            register_component(_make_component('b', share_link_key='dup_test_key'))
