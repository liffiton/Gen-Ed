# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from dataclasses import dataclass

from flask import Blueprint

from . import app_data
from .access import (
    Access,
    AccessControl,
    RequireComponent,
    check_access,
    control_blueprint_access,
)
from .auth import get_auth
from .class_config.types import ConfigItem, ConfigShareLink, ConfigTable
from .db import get_db


class UnknownFeatureError(Exception):
    def __init__(self, component_name: str, feature: str):
        super().__init__(f"Component {component_name!r} has no feature named {feature!r}.")


@dataclass(frozen=True, kw_only=True)
class ComponentFeature:
    # name/slug for referencing this feature -- will be in a namespace, referenced as "component:feature"
    # do not change this once in use or database entries will become out of sync
    name: str

    # name/description to be shown to users
    display_name: str
    description: str

    # names of other components used only by this feature
    # (see `GenEdComponent.dependencies`; do not repeat them there)
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class GenEdComponent:
    # name of the package that defined this component (used to locate schema and migration resources)
    # should be set to __package__ when initializing the component
    package: str

    # name/slug to register this component in the database and in-memory component registry
    # do not change this once in use or database entries will become out of sync
    name: str

    # name/description to be shown to users (inc. instructors when enabling/disabling components)
    display_name: str
    description: str

    # ..all items below here are optionally specified..
    # names of other components that must be registered in any application using this one
    # (checked when the application is built; registration order does not matter)
    # if only one feature uses a component, list it in that feature's `dependencies` instead
    dependencies: tuple[str, ...] = ()
    # "subcomponents" or "features" that can be enabled/disabled independently
    # refer to them in access controls with `RequireComponent(COMPONENT_NAME, feature=FEATURE_NAME)`
    features: tuple[ComponentFeature, ...] = ()
    # register the component's own routes or use this just to register a template folder
    blueprint: Blueprint | None = None
    # configuration for links to the component
    icon: str | None = None
    main_endpoint: str | None = None
    # configure a DataSource, used primarily to present data from this component to users, instructors, and admins
    data_source: app_data.DataSource | None = None
    # set up a table in the class configuration screen for configuring items for this component
    config_table: ConfigTable[ConfigItem] | None = None
    # links to this component's pages to offer for items in a config table (its own or a dependency's)
    # only offered when this component is available and enabled
    share_links: tuple[ConfigShareLink, ...] = ()
    # add a time series chart to the top of the admin dashboard
    admin_chart: app_data.ChartGenerator | None = None
    # register a DeletionHandler to properly delete or anonymize data for this component when deleting a user or class
    deletion_handler: app_data.DeletionHandler | None = None
    # relative path to an SQL schema file within the component package for any needed tables/indexes/views/etc.
    schema_file: str | None = None
    # relative path to a directory within the component package for schema migration scripts
    migrations_dir: str | None = None

    # availability control checks: all must pass for this component to be
    # available within a class/user context.  Will be automatically applied to
    # all routes in the component (see `__post_init__()`).
    # Other checks can be added manually to specific routes.
    # default: login required
    # NOTE: 'available' is independent from 'enabled.'
    availability_requirements: tuple[AccessControl, ...] = (Access.LOGIN, )

    # is this component enabled exactly when any component or feature that
    # depends on it is available and enabled (True) or
    # enabled by default but can be disabled per-class by the instructor (False)
    enabled_by_dependents: bool = False

    def __post_init__(self) -> None:
        """
        Automatically add access control to any stored blueprints requiring
        that this component be registered + available + enabled.
        """
        if self.blueprint is not None:
            control_blueprint_access(self.blueprint, RequireComponent(self.name))
        if self.config_table is not None and self.config_table.extra_routes is not None:
            control_blueprint_access(self.config_table.extra_routes, RequireComponent(self.name))

    @property
    def all_dependencies(self) -> tuple[str, ...]:
        """ The names of all components used by this component or any of its features. """
        return self.dependencies + tuple(name for f in self.features for name in f.dependencies)

    def is_enabled(self, feature: str | None = None) -> bool:
        """
        Returns True if this component (and optionally a specific feature) is enabled in the current class.
        """
        if feature is not None and feature not in {f.name for f in self.features}:
            # Don't let an unknown feature (e.g., a typo), which instructors can't disable, count as enabled.
            raise UnknownFeatureError(self.name, feature)

        if self.enabled_by_dependents:
            from .component_registry import has_active_dependent  # noqa: PLC0415 - component_registry imports this module
            return has_active_dependent(self.name)

        auth = get_auth()
        class_id = auth.cur_class.class_id if auth.cur_class else None

        if class_id is None:
            # Not in any class: use the default
            return True

        db = get_db()

        # Check the component itself and, if specified, the feature (namespaced)
        names_to_check = [self.name]
        if feature:
            names_to_check.append(f"{self.name}:{feature}")

        for name in names_to_check:
            check_row = db.execute(
                "SELECT enabled FROM class_components WHERE class_id=? AND component_name=?",
                [class_id, name]
            ).fetchone()

            # If either the component or (if specified) the feature are disabled, return False
            if check_row and not check_row['enabled']:
                return False

        # No entry in the database: use the default.
        return True

    def is_available(self) -> bool:
        """
        Returns True if this component is available in the current context,
        performing registered availability checks.

        NOTE: this does not check if the component is enabled; that can/should
        be checked independently.
        """
        return check_access(*self.availability_requirements)

