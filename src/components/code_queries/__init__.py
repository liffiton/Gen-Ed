# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from importlib import resources

from components.learning_contexts import contexts_config_table
from gened.class_config.types import ConfigShareLink
from gened.components import GenEdComponent

from .data import QueriesDeletionHandler, gen_query_charts, queries_data_source
from .helper import bp

_RESOURCES = resources.files(__name__)

gened_component = GenEdComponent(
    name="code_queries",
    display_name="CS Q&A",
    description="Ask an LLM for help with computer science and programming issues like planning, debugging, and understanding.  The response includes guardrails to avoid providing solution code.",
    dependencies=("contexts", ),
    blueprint=bp,
    icon="svg_qmark_circle",
    main_endpoint="helper.help_form",
    data_source=queries_data_source,
    share_links=(
        ConfigShareLink(
            table=contexts_config_table,
            key='context_help_form',
            label='Help form',
            endpoint='helper.help_form',
            item_name_arg='ctx_name',
        ),
    ),
    admin_chart=gen_query_charts,
    deletion_handler=QueriesDeletionHandler,
    schema_file=_RESOURCES.joinpath("schema.sql"),
    migrations_dir=_RESOURCES.joinpath("migrations"),
)

__all__ = [
    "gened_component",
]
