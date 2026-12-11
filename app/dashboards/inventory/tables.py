"""The inventory grid (`inv-grid`): Item / Qty / Condition / Qty Needed.

Each row also carries its database `id` (not shown as a column) so a save can
tell edited rows from new ones."""
from __future__ import annotations

from dash import dash_table

from app.dashboards.shell import BLUE, CRIMSON
from app.data.inventory import CONDITIONS

COLUMNS = (("Item", "item", "text"), ("Qty", "qty", "numeric"),
           ("Condition", "condition", "text"), ("Qty Needed", "qty_needed", "numeric"))

_HEADER = {"backgroundColor": "#161616", "color": "#fff", "fontWeight": "bold",
           "textTransform": "uppercase", "letterSpacing": "1px", "border": "none",
           "borderBottom": f"2px solid {BLUE}"}


def blank_row() -> dict:
    return {"id": None, "item": "", "qty": None, "condition": None, "qty_needed": None}


def inventory_table(rows: list[dict]) -> dash_table.DataTable:
    columns = [{"name": label, "id": cid, "type": ctype} for label, cid, ctype in COLUMNS]
    columns[2]["presentation"] = "dropdown"
    return dash_table.DataTable(
        id="inv-grid",
        columns=columns,
        data=rows,
        editable=False,
        row_deletable=False,
        sort_action="native",
        dropdown={"condition": {"options": [{"label": c, "value": c} for c in CONDITIONS]}},
        # Dash's in-table dropdown menu is otherwise clipped by the cell.
        css=[{"selector": ".Select-menu-outer", "rule": "display: block !important"}],
        style_table={"overflowX": "auto"},
        style_header=_HEADER,
        style_cell={"fontFamily": "Arial, sans-serif", "fontSize": "15px",
                    "padding": "8px 12px", "textAlign": "center",
                    "border": "1px solid #e4e4e4", "minWidth": "90px"},
        style_cell_conditional=[{"if": {"column_id": "item"}, "textAlign": "left",
                                 "fontWeight": "700", "minWidth": "220px"}],
        style_data_conditional=[{"if": {"filter_query": "{qty} < {qty_needed}",
                                        "column_id": "qty"},
                                 "color": CRIMSON, "fontWeight": "700"}],
    )
