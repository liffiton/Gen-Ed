# SPDX-FileCopyrightText: 2026 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

""" Deep links: saved links in an LMS that open a specific config item, shared by all LTI versions.

A deep link names a config item and the share link (the page) to open it with.
The LMS saves its launch URL, and launching it opens the item's page directly.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from flask import current_app, url_for

from gened.class_config.types import ConfigItem, ConfigShareLink, ConfigTable
from gened.component_registry import (
    get_available_config_tables,
    get_available_share_links,
    get_component_config_table_by_name,
    get_share_link_by_key,
)

from . import bp

# A name for the `/lti/` URL that does not depend on the view(s) handling it.
# This is only for building URLs; it does not handle any requests.
bp.add_url_rule("/", endpoint="link", build_only=True)


@dataclass(frozen=True)
class DeepLink:
    """ An item in a config table and a specific share link to open it with. """
    table: ConfigTable[ConfigItem]
    link: ConfigShareLink
    item: ConfigItem

    @property
    def title(self) -> str:
        """ The text to show for this link in the LMS. """
        return f"{current_app.config['APPLICATION_TITLE']}: {self.link.label} – {self.item.name}"  # noqa: RUF001 (en dash is intentional)

    @property
    def launch_url(self) -> str:
        """ The URL to save in the LMS.  Its format must not change, as saved links persist there. """
        return url_for("lti.link", _external=True, dl_table=self.table.name, dl_link=self.link.key, content_id=self.item.row_id)

    @property
    def content_url(self) -> str:
        """ The URL of the item's page in this app. """
        return self.link.render_url(self.item.name)


@dataclass(frozen=True)
class DeepLinkOption:
    """ A deep link that an instructor can choose to add to their LMS. """
    deep_link: DeepLink
    label: str

    @property
    def value(self) -> str:
        """ A unique identifier for this option in a form. """
        dl = self.deep_link
        return f"{dl.table.name}:{dl.link.key}:{dl.item.row_id}"


@dataclass(frozen=True)
class DeepLinkSection:
    """ All options for the items in one config table. """
    display_name: str
    options: list[DeepLinkOption]


def _get_availability_note(date: str) -> str:
    """ Return a note for an item that will not be available until the given date. """
    if date == "9999-12-31":  # sentinel date used to hide an item from students
        return "hidden from students"
    return f"not yet available; available {date}"


def _get_options(table: ConfigTable[ConfigItem]) -> list[DeepLinkOption]:
    """ Return one option per (item, share link) pair for one config table. """
    unavailable_dates = table.get_unavailable_dates()
    share_links = get_available_share_links(table)

    options: list[DeepLinkOption] = []
    for item in table.get_items():  # all items, incl. not-yet-available
        assert item.row_id is not None  # always set for items loaded from the database
        date = unavailable_dates.get(item.row_id)
        note = f" ({_get_availability_note(date)})" if date else ""
        options.extend(
            DeepLinkOption(DeepLink(table, link, item), label=f"{item.name} — {link.label}{note}")
            for link in share_links
        )
    return options


def get_deep_link_sections() -> list[DeepLinkSection]:
    """ Return all deep links that can be made to items in the current class, omitting any empty sections.

    All items are offered, including those not yet available and those hidden
    from students; they are labeled as such so it doesn't surprise the
    instructor (a deep link to a not-yet-available item still works).
    """
    return [
        DeepLinkSection(table.display_name, options)
        for table in get_available_config_tables()
        if (options := _get_options(table))
    ]


class DeepLinkError(Exception):
    """ A deep link cannot be used.  The message is for the log, not for users. """


def resolve_deep_link(link_args: Mapping[str, str]) -> DeepLink | None:
    """ Look up the deep link named by the query args of a launched URL (see `DeepLink.launch_url`).

    Returns None if the args do not name a deep link.  Raises DeepLinkError if
    they do, but it cannot be used.

    The item must exist in the current class, and both the table and the link
    must be available there (their access requirements met, and the components
    providing them enabled).  The target endpoint always comes from the
    registered ConfigShareLink definition, never from the request.  Deep links
    to items that are not yet marked available are allowed (the item is served,
    not gated).
    """
    dl_table = link_args.get('dl_table')
    dl_link = link_args.get('dl_link')
    content_id = link_args.get('content_id')
    if not (dl_table and dl_link and content_id):
        return None

    table = get_component_config_table_by_name(dl_table)
    if table is None:
        raise DeepLinkError(f"unknown dl_table {dl_table!r}")

    link = get_share_link_by_key(dl_link)
    if link is None:
        raise DeepLinkError(f"unknown dl_link {dl_link!r}")

    # Share link keys are globally unique, so the link must be checked against
    # the named table (a mismatched pair would otherwise resolve cross-table).
    if link.table.name != table.name:
        raise DeepLinkError(f"dl_link {dl_link!r} does not belong to dl_table {dl_table!r}")

    if table not in get_available_config_tables():
        raise DeepLinkError(f"dl_table {dl_table!r} not available")

    if link not in get_available_share_links(table):
        raise DeepLinkError(f"dl_link {dl_link!r} access denied")

    try:
        item_id = int(content_id)
    except ValueError:
        raise DeepLinkError(f"non-integer content_id {content_id!r}") from None

    item = table.get_item_by_id(item_id)
    if item is None:
        raise DeepLinkError(f"no {dl_table!r} item with id {item_id}")

    return DeepLink(table, link, item)
