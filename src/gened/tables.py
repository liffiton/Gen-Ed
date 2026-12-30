# SPDX-FileCopyrightText: 2024 Mark Liffiton <liffiton@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-only

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from re import sub
from sqlite3 import Row
from typing import Any, Literal, Self, TypeAlias

from markupsafe import Markup

from .filters import fmt_response_txt, fmt_user

Align: TypeAlias = Literal['left', 'right', 'center']

# Tags used in tables.html to choose how to render and sort each column.
# Changes here must be matched there.
ColKind: TypeAlias = Literal['text', 'num', 'bool', 'html', 'time', 'date']

# Longest string to send to the browser for a single table cell
MAX_CELL_LEN = 1000


@dataclass(frozen=True, kw_only=True)
class Col:
    name: str = field(kw_only=False)  # override kw_only so that only this argument can be positional
    kind: ColKind = field(default='text', init=False)  # fixed per class; subclasses override the default
    hidden: bool = False
    align: Align | None = None

    def render(self, val: Any) -> object:
        """ Prepare a cell value to be sent as JSON.
        By default, this just shortens overly-long strings (that the user doesn't
        care to see in the table and that will just waste bandwidth).
        """
        if isinstance(val, str) and len(val) > MAX_CELL_LEN:
            return f"{val[:MAX_CELL_LEN]} ..."
        return val


@dataclass(frozen=True, kw_only=True)
class NumCol(Col):
    align: Align = 'right'
    kind: ColKind = field(default='num', init=False)


@dataclass(frozen=True, kw_only=True)
class BoolCol(Col):
    url: str | None = None
    reload: bool | None = None
    align: Align = 'center'
    kind: ColKind = field(default='bool', init=False)


@dataclass(frozen=True, kw_only=True)
class HtmlCol(Col, ABC):
    """ Base for columns whose values are rendered to HTML on the server. """
    kind: ColKind = field(default='html', init=False)

    @abstractmethod
    def render(self, val: Any) -> Markup: ...


@dataclass(frozen=True, kw_only=True)
class UserCol(HtmlCol):
    def render(self, val: Any) -> Markup:
        return fmt_user(val)


@dataclass(frozen=True, kw_only=True)
class TimeCol(Col):
    kind: ColKind = field(default='time', init=False)


@dataclass(frozen=True, kw_only=True)
class DateCol(Col):
    kind: ColKind = field(default='date', init=False)


@dataclass(frozen=True, kw_only=True)
class ResponseCol(HtmlCol):
    def render(self, val: Any) -> Markup:
        return fmt_response_txt(val)


@dataclass(frozen=True)
class Action:
    text: str
    icon: str
    url: str
    id_col: int
    query_arg: str | None = None


@dataclass(frozen=True, kw_only=True)
class DataTableSpec:
    columns: list[Col]
    link_col: int | None = None
    link_template: str | None = None
    actions: list[Action] | None = None
    create_endpoint: str | None = None

    def with_hidden(self, col_name: str) -> Self:
        new_columns = [
            replace(col, hidden=True) if col.name == col_name else col
            for col in self.columns
        ]
        return replace(self, columns=new_columns)

    @property
    def num_hidden(self) -> int:
        return sum(1 for col in self.columns if col.hidden)


@dataclass(frozen=True, kw_only=True)
class DataTable:
    display_name: str
    spec: DataTableSpec
    data: list[Row]
    csv_link: str | None = None
    ajax_url: str | None = None

    @property
    def slug(self) -> str:
        """Derive an HTML-safe id from display_name."""
        return sub(r'[^a-z0-9]+', '-', self.display_name.lower().strip()).strip('-')

    @property
    def data_for_json(self) -> list[dict[str, Any]]:
        """ Prepare tabular data to be sent to simple-datatables as JSON.
        This renders each value using its column's render() method and converts
        into a format that simple-datatables accepts.
        """
        data = self.data
        cols = self.spec.columns
        assert not data or set(data[0].keys()).issuperset(col.name for col in cols), f"Data column headings must match column spec names: {data[0].keys()} {cols}"

        return [
            { col.name: col.render(row[col.name]) for col in cols }
            for row in data
        ]
