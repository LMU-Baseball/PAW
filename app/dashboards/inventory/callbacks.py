"""Inventory callbacks. Edit unlocks the grid (and the row delete x), Add item
appends a blank row, Save writes it and re-locks. Every one re-checks that
the user is a coach -- a player's layout has no grid, but a forged request
could still reach these."""
from __future__ import annotations

from dash import Input, Output, State, no_update
from flask_login import current_user

from app.dashboards.inventory import tables
from app.data import inventory


def _is_coach() -> bool:
    return bool(getattr(current_user, "is_coach", False))


def register_callbacks(dash_app) -> None:

    @dash_app.callback(
        Output("inv-grid", "editable", allow_duplicate=True),
        Output("inv-grid", "row_deletable", allow_duplicate=True),
        Output("inv-save-status", "children", allow_duplicate=True),
        Input("inv-edit", "n_clicks"),
        prevent_initial_call=True,
    )
    def _on_edit(n_clicks):
        if not n_clicks or not _is_coach():
            return no_update, no_update, no_update
        return True, True, "Editing: change any cell, x deletes a row, then Save."

    @dash_app.callback(
        Output("inv-grid", "data", allow_duplicate=True),
        Output("inv-grid", "editable", allow_duplicate=True),
        Output("inv-grid", "row_deletable", allow_duplicate=True),
        Output("inv-save-status", "children", allow_duplicate=True),
        Input("inv-add", "n_clicks"),
        State("inv-grid", "data"),
        prevent_initial_call=True,
    )
    def _on_add(n_clicks, rows):
        if not n_clicks or not _is_coach():
            return no_update, no_update, no_update, no_update
        return ((rows or []) + [tables.blank_row()], True, True,
                "Type the new item in the last row, then Save.")

    @dash_app.callback(
        Output("inv-grid", "data"),
        Output("inv-grid", "editable"),
        Output("inv-grid", "row_deletable"),
        Output("inv-loaded-ids", "data"),
        Output("inv-save-status", "children"),
        Input("inv-save", "n_clicks"),
        State("inv-grid", "data"),
        State("inv-loaded-ids", "data"),
        prevent_initial_call=True,
    )
    def _on_save(n_clicks, rows, loaded_ids):
        if not n_clicks or not _is_coach():
            return no_update, no_update, no_update, no_update, no_update
        inventory.save_items(rows, loaded_ids, updated_by=getattr(current_user, "id", None))
        fresh = inventory.list_items()
        return fresh, False, False, [r["id"] for r in fresh], "Saved."
