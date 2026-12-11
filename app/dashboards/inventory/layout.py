"""Inventory page: coaches only. Players and recruits get a short notice and
none of the grid or controls (the callbacks re-check the coach role too)."""
from __future__ import annotations

from dash import dcc, html
from flask_login import current_user

from app.dashboards import shell
from app.dashboards.inventory import tables
from app.data import inventory


def serve_layout() -> html.Div:
    if not current_user.is_authenticated:
        return html.Div("Please log in.")
    head = shell.header(back_href="/pitching", back_label="← Pitching")
    if not getattr(current_user, "is_coach", False):
        return html.Div([head, html.P("Inventory is for coaches.",
                                      style={"padding": "24px", "textAlign": "center"})])
    rows = inventory.list_items()
    add = html.Button("Add item", id="inv-add", n_clicks=0, style=shell._btn_style(shell.BLUE))
    return html.Div([
        head,
        dcc.Store(id="inv-loaded-ids", data=[r["id"] for r in rows]),
        html.Div([
            shell.section("Inventory"),
            html.P("Edit to change counts or condition; Add item for a new row; the x on a "
                   "row deletes it. Nothing changes until you Save. A Qty in red is below "
                   "Qty Needed.", style={"textAlign": "center", "color": "#555",
                                         "fontSize": "14px", "margin": "0"}),
            shell.edit_save_buttons("inv-edit", "inv-save", "inv-save-status", extra=[add]),
            tables.inventory_table(rows),
        ], style={"maxWidth": "900px", "margin": "0 auto", "padding": "0 16px 32px"}),
    ])
