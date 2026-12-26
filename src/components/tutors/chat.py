# SPDX-FileCopyrightText: 2023 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

import asyncio
from collections.abc import AsyncGenerator, Iterator
from typing import TypeAlias

import msgspec
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    stream_with_context,
    url_for,
)
from werkzeug.wrappers.response import Response

from components.learning_contexts import (
    ContextConfig,
    contexts_config_table,
)
from gened.access import (
    Access,
    RequireComponent,
    check_access,
    route_requires,
)
from gened.app_data import DataAccessError
from gened.auth import get_auth
from gened.classes import switch_class
from gened.db import get_db
from gened.llm import LLM, ChatMessage, with_llm
from gened.openai_client import LLMResponseError

from . import prompts
from .chat_helpers import create_guided_chat, create_inquiry_chat
from .data import (
    chats_data_source,
    get_recent_chats,
    guided_tutor_config_table,
)
from .data_types import ChatData, GuidedAnalysis, Usage

MAX_MESSAGE_LEN = 10_000

bp = Blueprint('tutors', __name__, url_prefix='/tutor', template_folder='templates')

# NOTE: Blueprint default access controls set in __init__ via availability_requirements


@bp.route("/new")
@bp.route("/new/<int:class_id>")
def new_chat_form(class_id: int | None = None) -> Response | str:
    auth = get_auth()

    if class_id is not None:
        success = switch_class(class_id)
        if not success:
            current_app.logger.warning(f"User {auth.user_id} failed to switch to class {class_id}.")
            # Can't access the specified class
            flash("Cannot access specified class.  Make sure you are logged in correctly before using this link.", "danger")
            return make_response(render_template("error.html"), 400)

        contexts = None
        tutors = None

        if 'ctx_name' in request.args:
            ctx_name = request.args['ctx_name']
            context = contexts_config_table.get_item_by_name(ctx_name)
            if not context:
                flash(f"Context not found: '{ctx_name}'", "danger")
                return make_response(render_template("error.html"), 400)
            contexts = {context.name: context.desc_html()}
        elif 'tutor_name' in request.args:
            tutor_name = request.args['tutor_name']
            tutor = guided_tutor_config_table.get_item_by_name(tutor_name)
            if not tutor:
                flash(f"Tutor not found: '{tutor_name}'", "danger")
                return make_response(render_template("error.html"), 400)
            tutors = [tutor]
        else:
            return make_response(render_template("error.html"), 400)

    else:
        # All contexts and all guided tutors
        contexts_list = contexts_config_table.get_items(available_only=True)
        # turn into format we can pass to js via JSON
        contexts = {ctx.name: ctx.desc_html() for ctx in contexts_list}

        # Get all pre-defined guided tutors that are available:
        #   current date anywhere on earth (using UTC+12) is at or after the saved date
        tutors = guided_tutor_config_table.get_items(available_only=True)

    # check if each feature is enabled
    if not check_access(RequireComponent("tutors", "inquiry")):
        contexts = None  # don't display the form
    if not check_access(RequireComponent("tutors", "guided")):
        tutors = None  # don't display the form

    recent_chats = get_recent_chats()

    return render_template("tutor_new_form.html", contexts=contexts, tutors=tutors, recent_chats=recent_chats)


@bp.route("/new/inquiry", methods=["POST"])
@route_requires(Access.CLASS_ENABLED, RequireComponent("tutors", feature="inquiry"))
@with_llm(spend_token=True)
def new_inquiry_chat(llm: LLM) -> Response:
    topic = request.form['topic']
    context: ContextConfig | None = None

    if context_name := request.form.get('context'):
        context = contexts_config_table.get_item_by_name(context_name)
        if context is None:
            flash(f"Context not found: {context_name}", "danger")
            return make_response(render_template("error.html"), 400)

    chat = create_inquiry_chat(topic, context)

    try:
        run_chat_round(llm, chat)
    except LLMResponseError as e:
        # On error, erase the nascent chat and tell the user what happened.
        erase_chat(chat)
        flash(str(e), 'danger')
        return make_response(render_template("error.html"), 502)

    return redirect(url_for("tutors.chat_interface", chat_id=chat.id))


@bp.route("/new/guided", methods=["POST"])
@route_requires(Access.CLASS_ENABLED, RequireComponent("tutors", feature="guided"))
@with_llm(spend_token=True)
def new_guided_chat(llm: LLM) -> Response:
    auth = get_auth()
    assert auth.cur_class is not None

    tutor_id = request.form['tutor_id']
    tutor_config = guided_tutor_config_table.get_item_by_id(int(tutor_id))

    if tutor_config is None:
        flash("Tutor not found.", "danger")
        return make_response(render_template("error.html"), 400)

    chat = create_guided_chat(tutor_config)

    if tutor_config.opening_message:
        # Use the pre-generated/instructor-written opening message; no LLM call needed.
        chat.messages.append({
            'role': 'assistant',
            'content': tutor_config.opening_message,
        })
        save_chat(chat)
    else:
        # Fallback: no saved opening message, generate one live.
        try:
            run_chat_round(llm, chat)
        except LLMResponseError as e:
            # On error, erase the nascent chat and tell the user what happened.
            erase_chat(chat)
            flash(str(e), 'danger')
            return make_response(render_template("error.html"), 502)

    return redirect(url_for("tutors.chat_interface", chat_id=chat.id))


@bp.route("/<int:chat_id>")
def chat_interface(chat_id: int) -> str | Response:
    try:
        chat_data = get_chat(chat_id)
    except DataAccessError:
        abort(400, "Invalid id.")

    is_owner = _is_owner(chat_data)

    # The sidebar lists the current user's own chats, so it is only shown with their own chats.
    recent_chats = get_recent_chats() if is_owner else []

    # Explain to the owner why they can't post if they are not in the chat's class.
    # (If they are but still can't post, the class is archived, and base.html says so.)
    show_class_notice = is_owner and not _in_chat_class(chat_data)

    return render_template(
        "tutor_view.html",
        chat=chat_data,
        is_owner=is_owner,
        show_class_notice=show_class_notice,
        recent_chats=recent_chats,
        can_post=can_post_to_chat(chat_data),
    )


def _is_owner(chat: ChatData) -> bool:
    return get_auth().user_id == chat.user_id


def _in_chat_class(chat: ChatData) -> bool:
    auth = get_auth()
    # Without the None check, a chat with no class would match a user with no current class.
    return auth.cur_class is not None and auth.cur_class.class_id == chat.class_id


def can_post_to_chat(chat: ChatData) -> bool:
    """ Check whether the current user may add messages to the given chat.

    This is stricter than the read access checked in get_chat().  Only the
    chat's owner may post, and only while the chat's class is their current
    class, because the current class determines which LLM endpoint receives the
    chat's contents (including its system prompt).
    """
    return _is_owner(chat) and _in_chat_class(chat) and check_access(Access.CLASS_ENABLED)


def get_chat(chat_id: int) -> ChatData:
    """ Load a chat, checking only that the current user may *view* it.
    Use can_post_to_chat() before modifying it or sending it to an LLM.
    """
    chat_row = chats_data_source.get_row(chat_id)

    chat_json = chat_row['chat_json']

    try:
        chat_data = msgspec.json.decode(chat_json, type=ChatData)
    except msgspec.DecodeError as e:
        current_app.logger.error(f"Failed to decode chat {chat_id} from database. Error: {e}")
        raise DataAccessError from e

    return msgspec.structs.replace(
        chat_data,
        id=chat_id,
        user_id=chat_row['user_id'],
        user_json=chat_row['user'],
        class_id=chat_row['class_id'],
        class_name=chat_row['class_name'],
    )


def save_chat(chat_data: ChatData) -> None:
    # remove redundant items (already stored elsewhere in db)
    # the Struct's omit_default=True will keep them from being encoded
    filtered = msgspec.structs.replace(
        chat_data,
        id=None,
        user_id=None,
        user_json=None,
        class_id=None,
        class_name=None,
    )

    db = get_db()
    db.execute(
        "UPDATE chats SET chat_json=? WHERE id=?",
        [msgspec.json.encode(filtered).decode(), chat_data.id]
    )
    db.commit()


def erase_chat(chat_data: ChatData) -> None:
    db = get_db()
    db.execute("DELETE FROM chats WHERE id=?", [chat_data.id])
    db.commit()


def run_chat_round(llm: LLM, chat: ChatData) -> None:
    """ Run a single round of the given chat with the given LLM, without streaming.

    Updates the chat in the database.  Raises LLMResponseError on failure.
    """
    async def run() -> None:
        async for _ in stream_chat_round(llm, chat):
            pass
        await analyze_chat(llm, chat)
    asyncio.run(run())


async def stream_chat_round(llm: LLM, chat: ChatData) -> AsyncGenerator[str, None]:
    """ Run a single round of the given chat with the given LLM, yielding
    pieces of the response text.

    The chat is only updated and saved once the full response has been received.
    Raises LLMResponseError if there is no usable response.
    """
    msgs = chat.openai_messages[:]

    if len(msgs) == 0 or (len(msgs) == 1 and msgs[0]['role'] == 'system'):
        # Gemini, at least, requires a user message to start, but we don't need
        # to save or display it, so only add this to the copy of the messages
        # rather than updating the messages in the `chat` object.
        msgs.append({
            'role': 'user',
            'content': 'Please generate an initial message for the user.',
        })

    response_txt = ""
    async for item in llm.stream_completion(messages=msgs):
        if isinstance(item, str):
            yield item
            response_txt += item
        else:
            chat.usages.append(msgspec.convert(item.model_dump(), Usage))

    # Update the chat w/ the response (and persist to the DB)
    chat.messages.append({
        'role': 'assistant',
        'content': response_txt,
    })
    save_chat(chat)


async def analyze_chat(llm: LLM, chat: ChatData) -> None:
    """ Summarize/analyze the chat so far, if it is a guided chat, and save the results. """
    if chat.mode != "guided":
        return

    analyze_messages: list[ChatMessage] = [
        *chat.openai_messages,
        {'role': 'user', 'content': prompts.guided_analyze_tpl.render(chat=chat)},
    ]
    analyze_response, analyze_response_txt = await llm.get_completion(
        messages=analyze_messages,
        extra_args={
            'response_format': {'type': 'json_object'},
        },
    )
    if 'error' in analyze_response:
        return  # already logged; keep the previous analysis

    try:
        analysis = msgspec.json.decode(analyze_response_txt, type=GuidedAnalysis)
    except msgspec.DecodeError:
        current_app.logger.warning(f"Invalid JSON response in analyze_chat: {analyze_response_txt}")
    else:
        chat.analysis = analysis
        save_chat(chat)


@bp.route("/progress/<int:chat_id>")
def get_progress(chat_id: int) -> str:
    try:
        chat_data = get_chat(chat_id)
    except DataAccessError:
        abort(400, "Invalid id.")

    return render_template("progress_widget.html", chat=chat_data)


class DeltaEvent(msgspec.Struct, tag="delta"):
    """ A piece of the response text. """
    text: str

class DoneEvent(msgspec.Struct, tag="done"):
    """ The response is complete, and the chat has been saved. """

class ErrorEvent(msgspec.Struct, tag="error"):
    """ The response failed, and nothing has been saved. """
    message: str

ChatEvent: TypeAlias = DeltaEvent | DoneEvent | ErrorEvent


async def _stream_chat_events(llm: LLM, chat: ChatData) -> AsyncGenerator[ChatEvent, None]:
    """ Run a chat round as a stream of events for the front-end.

    If the front-end receives neither a DoneEvent nor an ErrorEvent (e.g., the
    connection is lost), it can't know whether the chat was saved, because saving
    happens before the DoneEvent is sent.  It must check the chat's saved messages
    before letting the user re-submit.
    """
    try:
        async for text in stream_chat_round(llm, chat):
            yield DeltaEvent(text)
    except LLMResponseError as e:
        yield ErrorEvent(str(e))
        return

    try:
        yield DoneEvent()
    finally:
        # The chat has been saved, so analyze it even if the client has disconnected.
        # The stream stays open during the analysis; its end tells the front-end that the progress is up to date.
        await analyze_chat(llm, chat)


def _encode_sse(events: AsyncGenerator[ChatEvent, None]) -> Iterator[bytes]:
    """ Encode events as server-sent events, "translating" the async generator into a sync generator. """
    with asyncio.Runner() as runner:
        try:
            while (event := runner.run(anext(events, None))) is not None:
                yield b"data: " + msgspec.json.encode(event) + b"\n\n"
        finally:
            # If stopped early (the client disconnected), let the generator clean up while the event loop is available.
            runner.run(events.aclose())


# Errors detected before streaming starts are returned as JSON.
# (with_llm() also rejects users in a disabled class.)
@bp.route("/post_message.sse", methods=["POST"])  # '.sse' extension needed for reverse proxy config to disable buffering / allow streaming
@with_llm(spend_token=True, is_api=True)
def new_message(llm: LLM) -> Response | tuple[dict[str, str], int]:
    chat_id = int(request.form["id"])
    new_msg = request.form["message"]

    if len(new_msg) > MAX_MESSAGE_LEN:
        current_app.logger.warning(
            "Rejecting chat message by user %d: %d chars (max %d)",
            get_auth().user_id, len(new_msg), MAX_MESSAGE_LEN
        )
        return {"error": f"Message is too long (max {MAX_MESSAGE_LEN:,} characters)."}, 400

    # Get the specified chat
    try:
        chat = get_chat(chat_id)
    except DataAccessError:
        return {"error": "Invalid id."}, 400

    if not can_post_to_chat(chat):
        current_app.logger.warning("Rejecting chat message by user %d: not permitted to post to chat %d", get_auth().user_id, chat_id)
        return {"error": "You can only post to your own chats, from the class they were created in."}, 403

    # Add the new message to the chat, but don't save it: it will be saved along
    # with the response, if that succeeds.  (If it was not saved, the front-end
    # lets the user re-submit it.)
    chat.messages.append({
        'role': 'user',
        'content': new_msg,
    })

    return Response(
        stream_with_context(_encode_sse(_stream_chat_events(llm, chat))),
        mimetype="text/event-stream",
    )
