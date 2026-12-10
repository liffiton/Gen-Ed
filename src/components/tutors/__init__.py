# SPDX-FileCopyrightText: 2025 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from gened.components import ComponentFeature, GenEdComponent

from .chat import bp as bp
from .data import (
    TutorsDeletionHandler,
    chats_data_source,
    gen_chats_chart,
    guided_tutor_config_table,
)

gened_component = GenEdComponent(
    package=__package__,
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
    schema_file="schema.sql",
    migrations_dir="migrations",
    features=[
        ComponentFeature(name="inquiry", display_name="Inquiry Chats", description="Students can initiate Inquiry Chats about any topic of question of interest to them."),
        ComponentFeature(name="study_guide", display_name="Study Guides", description="Students can create a personalized study guide by entering a topic and a learning goal; the tutor assesses what they already know and adapts as they learn."),
        ComponentFeature(name="guided", display_name="Focused Tutors", description="Instructors can design Focused Tutors for students with pre-defined learning objectives and assessment questions (e.g., to be used as reinforcement and/or low-stakes assessments following a reading or video)."),
    ],
)

__all__ = [
    "gened_component",
]
