# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from importlib import resources

from components.learning_contexts import contexts_config_table
from gened.access import RequireComponent
from gened.class_config.types import ConfigShareLink
from gened.components import ComponentFeature, GenEdComponent

from .chat import bp as bp
from .data import (
    TutorsDeletionHandler,
    chats_data_source,
    gen_chats_chart,
    guided_tutor_config_table,
)

_RESOURCES = resources.files(__name__)

gened_component = GenEdComponent(
    name="tutors",
    display_name="Tutors",
    description="Chat with an LLM configured to interact as a tutor focused on teaching and learning.",
    blueprint=bp,
    icon="svg_messages_square",
    main_endpoint="tutors.new_chat_form",
    data_source=chats_data_source,
    admin_chart=gen_chats_chart,
    config_table=guided_tutor_config_table,
    deletion_handler=TutorsDeletionHandler,
    schema_file=_RESOURCES.joinpath("schema.sql"),
    migrations_dir=_RESOURCES.joinpath("migrations"),
    features=(
        ComponentFeature(
            name="inquiry",
            display_name="Inquiry Chats",
            description="Students can initiate Inquiry Chats about any topic of question of interest to them.",
            dependencies=("contexts", ),
        ),
        ComponentFeature(name="guided", display_name="Focused Tutors", description="Instructors can design Focused Tutors for students with pre-defined learning objectives and assessment questions (e.g., to be used as reinforcement and/or low-stakes assessments following a reading or video)."),
    ),
    share_links=(
        ConfigShareLink(
            table=contexts_config_table,
            key='context_inquiry_chat',
            label='Inquiry chat',
            endpoint='tutors.new_chat_form',
            item_name_arg='ctx_name',
            extra_requirements=(RequireComponent('tutors', feature='inquiry'), ),
        ),
        ConfigShareLink(
            table=guided_tutor_config_table,
            key='focused_tutor_chat',
            label='Focused tutor chat',
            endpoint='tutors.new_chat_form',
            item_name_arg='tutor_name',
            extra_requirements=(RequireComponent('tutors', feature='guided'), ),
        ),
    ),
)

__all__ = [
    "gened_component",
]
