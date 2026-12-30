# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from importlib import resources

from flask import Blueprint

from gened.components import GenEdComponent

from .config_table import contexts_config_table
from .model import ContextConfig

_RESOURCES = resources.files(__name__)

# This component does not have any routes, but we use a Blueprint to register
# its templates folder for the template fragments it provides.
bp = Blueprint('contexts', __name__, template_folder='templates')

gened_component = GenEdComponent(
    name="contexts",
    display_name="Learning Contexts",
    description="Instructors can define learning contexts that provide additional information to LLMs along with individual queries or chats.",
    blueprint=bp,
    config_table=contexts_config_table,
    migrations_dir=_RESOURCES.joinpath("migrations"),
    enabled_by_dependents=True,  # not toggleable by instructors; only useful to components that use contexts
)

__all__ = [
    "ContextConfig",
    "contexts_config_table",
    "gened_component",
]
