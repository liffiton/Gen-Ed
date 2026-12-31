# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import re
from collections.abc import Iterable
from typing import TypeGuard

from flask import current_app

from . import app_data
from .access import RequireComponent, check_access
from .class_config.types import ConfigItem, ConfigShareLink, ConfigTable
from .components import GenEdComponent

# share link keys must be simple slugs (they appear in persisted deep-link URLs)
SHARE_LINK_KEY_RE = re.compile(r'[a-z0-9_]+')


class MissingDependencyError(Exception):
    def __init__(self, missing: list[str]):
        super().__init__(f"Component dependencies not registered: {'; '.join(missing)}.  Add them with builder.add_component().")


################################
# Component registry interface
#
def is_component_registry(obj: object) -> TypeGuard[dict[str, GenEdComponent]]:
    """ Determines whether all objects in the list are GenEdComponents """
    if not isinstance(obj, dict):
        return False

    keys_are_strings = all( isinstance(x, str) for x in obj )
    values_are_components = all( isinstance(x, GenEdComponent) for x in obj.values() )
    return keys_are_strings and values_are_components


def get_component_registry() -> dict[str, GenEdComponent]:
    key = 'gen_ed_components'

    # Create an empty registry if not present yet
    if key not in current_app.extensions:
        new_registry: dict[str, GenEdComponent] = dict()
        current_app.extensions[key] = new_registry

    components = current_app.extensions[key]
    assert is_component_registry(components)
    return components


def register_component(component: GenEdComponent) -> None:
    registry = get_component_registry()

    # raise an exception if duplicate package added
    assert component.name not in registry

    registry[component.name] = component
    _check_share_link_keys()


def check_dependencies() -> None:
    """Raise MissingDependencyError if any registered component depends on one that is not registered.

    To be called once all components are registered, so they can be registered in any order.
    """
    registry = get_component_registry()
    missing = [
        f"{c.name!r} requires {name!r}"
        for c in registry.values() for name in c.all_dependencies if name not in registry
    ]
    if missing:
        raise MissingDependencyError(missing)


def has_active_dependent(name: str) -> bool:
    """Return True if any component or feature that depends on the named component is available and enabled."""
    for c in get_registered_components():
        if name in c.dependencies and check_access(RequireComponent(c.name)):
            return True
        for f in c.features:
            if name in f.dependencies and check_access(RequireComponent(c.name, feature=f.name)):
                return True
    return False


def _check_share_link_keys() -> None:
    """Validate share-link keys across all registered components.

    Keys must match SHARE_LINK_KEY_RE and be globally unique (a duplicate
    would make deep-link launches ambiguous).
    """
    owners: dict[str, str] = {}
    for c in get_component_registry().values():
        for link in c.share_links:
            assert SHARE_LINK_KEY_RE.fullmatch(link.key), (
                f"invalid share link key {link.key!r} in component {c.name!r} "
                f"(keys must match {SHARE_LINK_KEY_RE.pattern!r})"
            )
            assert link.key not in owners, (
                f"duplicate share link key {link.key!r} "
                f"(components {owners[link.key]!r} and {c.name!r})"
            )
            owners[link.key] = c.name


def get_component_data_source_by_name(name: str) -> app_data.DataSource | None:
    components = get_registered_components()
    for c in components:
        if (ds := c.data_source) and ds.table_name == name:
            return ds
    return None


def get_component_config_table_by_name(name: str) -> ConfigTable[ConfigItem] | None:
    components = get_registered_components()
    for c in components:
        if (ct := c.config_table) and ct.name == name:
            return ct
    return None


def get_share_link_by_key(key: str) -> ConfigShareLink | None:
    """Return the registered share link with the given key, or None.

    Share link keys are globally unique (enforced at registration), so at
    most one link can match.
    """
    for c in get_registered_components():
        for link in c.share_links:
            if link.key == key:
                return link
    return None


def get_available_config_tables() -> list[ConfigTable[ConfigItem]]:
    """Return the config tables that can be used in the current context.

    A table is only usable if the component it belongs to is available and
    enabled and the table's own availability requirements are met.
    """
    return [
        table for c in get_registered_components()
        if (table := c.config_table) is not None
        and check_access(RequireComponent(c.name), *table.availability_requirements)
    ]


def get_available_share_links(table: ConfigTable[ConfigItem]) -> list[ConfigShareLink]:
    """Return the share links for items in the given table that can be used in the current context.

    A link is only usable if the component providing it is available and
    enabled and the link's own extra requirements are met.
    """
    return [
        link for c in get_registered_components() for link in c.share_links
        if link.table.name == table.name
        and check_access(RequireComponent(c.name), *link.extra_requirements)
    ]


def get_registered_components() -> Iterable[GenEdComponent]:
    return get_component_registry().values()


def get_navbar_components() -> list[GenEdComponent]:
    return [
        c for c in get_registered_components()
        if c.main_endpoint and check_access(RequireComponent(c.name))
    ]
