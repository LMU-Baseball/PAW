"""Live Bullpens Dash app factory, mounted at /dash/live_bullpen/."""
from __future__ import annotations

from dash import Dash

from app.dashboards.live_bullpen import callbacks, layout
from app.dashboards.shell import index_string


def build_live_bullpen_dash(server) -> Dash:
    dash_app = Dash(__name__, server=server, url_base_pathname="/dash/live_bullpen/",
                    suppress_callback_exceptions=True, compress=True)
    dash_app.index_string = index_string()
    dash_app.layout = layout.serve_layout
    callbacks.register_callbacks(dash_app)
    return dash_app
