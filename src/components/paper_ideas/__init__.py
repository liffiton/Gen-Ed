# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from importlib import resources

from gened.components import GenEdComponent

from .data import DeletionHandler, queries_data_source
from .helper import bp

_RESOURCES = resources.files(__name__)

gened_component = GenEdComponent(
    name="paper_ideas",
    display_name="Paper Ideas",
    description="Brainstorm ideas for paper topics based on a writing prompt and initial seed ideas you provide.",
    blueprint=bp,
    icon="svg_qmark_circle",
    main_endpoint="paper_ideas.help_form",
    data_source=queries_data_source,
    deletion_handler=DeletionHandler,
    schema_file=_RESOURCES.joinpath("schema.sql"),
    migrations_dir=_RESOURCES.joinpath("migrations"),
)

__all__ = [
    "gened_component",
]
