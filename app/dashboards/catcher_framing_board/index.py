"""Dash app factory for catcher framing leaderboard."""
from dash import Dash

from app.dashboards.shell import index_string
from app.dashboards.catcher_framing_board import callbacks, layout


def build_catcher_framing_board_dash(server) -> Dash:
    dash_app = Dash(__name__, server=server,
                    url_base_pathname="/dash/catcher_framing_board/",
                    suppress_callback_exceptions=True, compress=True)
    dash_app.index_string = index_string()
    dash_app.layout = layout.serve_layout
    callbacks.register_callbacks(dash_app)
    return dash_app
