# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from components.learning_contexts import ContextConfig
from gened.auth import get_auth

from . import prompts
from .data_types import (
    ChatData,
    ChatMode,
    GuidedAnalysis,
    GuidedObjectiveProgress,
    TutorConfig,
)


def build_guided_chat(tutor_config: TutorConfig) -> ChatData:
    """ Build a new guided chat, without any opening message and without saving it. """
    auth = get_auth()

    # Get documents marked for use in chat
    chat_docs = [doc for doc in tutor_config.documents if 'chat' in doc.use_in]

    tikz_enabled = 'tikz_experiment' in auth.class_experiments
    sys_prompt = prompts.guided_sys_msg_tpl.render(tutor_config=tutor_config, documents=chat_docs, tikz_enabled=tikz_enabled)

    chat = _build_chat(tutor_config.topic, context_name=None, sys_prompt=sys_prompt, mode="guided")

    chat.analysis = GuidedAnalysis(
        summary = "",
        progress = [
            GuidedObjectiveProgress(obj.name, "not started")
            for obj in tutor_config.objectives
        ],
    )

    return chat


def build_inquiry_chat(topic: str, context: ContextConfig | None) -> ChatData:
    """ Build a new inquiry chat, without any opening message and without saving it. """
    auth = get_auth()

    context_name = context.name if context else None
    context_string = context.prompt_str() if context else None

    tikz_enabled = 'tikz_experiment' in auth.class_experiments
    sys_prompt = prompts.inquiry_sys_msg_tpl.render(topic=topic, context=context_string, tikz_enabled=tikz_enabled)

    return _build_chat(topic, context_name, sys_prompt, "inquiry")


def _build_chat(topic: str, context_name: str | None, sys_prompt: str, mode: ChatMode) -> ChatData:
    # The user and class are not set here: they are stored in their own database columns, not in the chat's JSON.
    return ChatData(
        topic=topic,
        context_name=context_name,
        messages=[{"role": "system", "content": sys_prompt}],
        mode=mode,
    )
