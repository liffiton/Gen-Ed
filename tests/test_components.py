# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Test the framework's handling of components, using made-up components.

See test_component_boundaries.py for checks of the actual components.
"""

import pytest
from flask import Flask

from gened.access import RequireComponent, check_access
from gened.component_registry import register_component
from gened.components import GenEdComponent, UnknownFeatureError


def _make_component(name: str = 'test') -> GenEdComponent:
    return GenEdComponent(
        package='test',
        name=name,
        display_name='Test',
        description='',
        availability_requirements=(),
    )


def test_unknown_feature_raises(app: Flask) -> None:
    """ A feature its component does not list (e.g., a typo) must not silently count as enabled. """
    with app.test_request_context():
        register_component(_make_component())
        with pytest.raises(UnknownFeatureError, match="'typo'"):
            check_access(RequireComponent('test', feature='typo'))
