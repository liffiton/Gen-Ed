# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Enforce the boundaries between the framework, components, and applications.

See "Component Boundaries" in DEVELOPING.md.  Components are discovered
automatically, so new components are checked without any changes here.
"""

import ast
import importlib
import pkgutil
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest

import components
from gened.app_data import Filters
from gened.base import GenEdAppBuilder
from gened.component_registry import MissingDependencyError
from gened.components import GenEdComponent
from gened.db_admin import init_db

SRC = Path(components.__file__).parents[1]
APPLICATIONS = ['codehelp', 'starburst']
COMPONENTS = [m.name for m in pkgutil.iter_modules(components.__path__) if m.ispkg]


def _imports(package: str) -> Iterator[tuple[str, list[str]]]:
    """ Yield (location, dotted path parts) for everything imported anywhere in a package. """
    for path in sorted((SRC / package.replace('.', '/')).rglob('*.py')):
        parent = '.'.join(path.parent.relative_to(SRC).parts)
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name('.' * node.level + (node.module or ''), parent)
                targets = [f'{module}.{alias.name}' for alias in node.names]
            else:
                continue
            for target in targets:
                yield f'{path.relative_to(SRC)}:{node.lineno} imports {target}', target.split('.')


def _is_component_internal(parts: list[str]) -> bool:
    """ True if an import reaches a module inside a component, bypassing its __init__.py. """
    if parts[0] != 'components' or len(parts) < 3:
        return False
    path = SRC.joinpath(*parts[:3])
    return path.is_dir() or path.with_suffix('.py').exists()


def test_framework_does_not_import_components_or_applications() -> None:
    forbidden = {'components', *APPLICATIONS}
    assert [loc for loc, parts in _imports('gened') if parts[0] in forbidden] == []


@pytest.mark.parametrize('name', COMPONENTS)
def test_component_imports(name: str) -> None:
    """ Components may not import applications or the internals of other components. """
    assert [
        loc for loc, parts in _imports(f'components.{name}')
        if parts[0] in APPLICATIONS or (_is_component_internal(parts) and parts[1] != name)
    ] == []


def _get_component(package_name: str) -> GenEdComponent:
    component = importlib.import_module(f'components.{package_name}').gened_component
    assert isinstance(component, GenEdComponent)
    return component


def _make_builder(tmp_path: Path) -> GenEdAppBuilder:
    # 'components' is only used as an import name with no schema or migrations of its own
    return GenEdAppBuilder(
        'components',
        {'TESTING': True, 'APPLICATION_TITLE': 'Test', 'DATABASE_NAME': 'test.db', 'DOCS_DIR': tmp_path},
        tmp_path,
    )


@pytest.mark.parametrize('name', COMPONENTS)
def test_component_dependencies_declared(name: str) -> None:
    """ A component must declare a dependency on every other component it imports. """
    declared = _get_component(name).dependencies
    assert [
        loc for loc, parts in _imports(f'components.{name}')
        if parts[0] == 'components' and len(parts) > 1 and parts[1] != name
        and _get_component(parts[1]).name not in declared
    ] == []


def test_missing_dependency_prevents_startup(tmp_path: Path) -> None:
    builder = _make_builder(tmp_path)
    builder.add_component(_get_component('tutors'))
    with pytest.raises(MissingDependencyError, match="'tutors' requires 'contexts'"):
        builder.build()


def test_dependencies_may_be_registered_in_any_order(tmp_path: Path) -> None:
    builder = _make_builder(tmp_path)
    builder.add_component(_get_component('tutors'))
    builder.add_component(_get_component('learning_contexts'))
    builder.build()


@pytest.mark.parametrize('name', APPLICATIONS)
def test_application_imports(name: str) -> None:
    """ Applications may not import the internals of components. """
    assert [loc for loc, parts in _imports(name) if _is_component_internal(parts)] == []


@pytest.mark.parametrize('name', COMPONENTS)
def test_component_sql_is_self_contained(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ A component's SQL may only use its own tables and the common schema.

    With no other component registered, no other component's tables exist, so
    any query that uses one raises an sqlite3.OperationalError.
    """
    component = _get_component(name)

    # leave out any dependencies so that their tables don't exist, either
    monkeypatch.setattr('gened.base.check_dependencies', lambda: None)

    if component.data_source is None:
        # the activity views can't be built without at least one data source
        monkeypatch.setattr('gened.db_admin.rebuild_views', lambda: None)

    builder = _make_builder(tmp_path)
    builder.add_component(component)
    app = builder.build()

    with app.app_context():
        init_db()
        if component.data_source:
            component.data_source.get_data(Filters(), limit=-1, offset=0).fetchall()
        if component.admin_chart:
            component.admin_chart(Filters())
        if component.deletion_handler:
            component.deletion_handler.delete_user_data(1)
            component.deletion_handler.delete_class_data(1)
