"""Item 2: the per-game coach note moves into the left column, under the KPI
sidebar (condensed), on all three game dashboards. It must be a sibling of the
sidebar container (not inside the tab-content column, whose children are
replaced on selection change), so its render callback is never clobbered."""
import inspect

import pytest


@pytest.mark.parametrize("module", ["hitting", "pitching", "catching"])
def test_note_card_in_left_column_not_main(module):
    layout = __import__(f"app.dashboards.{module}.layout", fromlist=["layout"])
    src = inspect.getsource(layout)
    assert f'note_card("{module}")' in src
    # left column widened for the note textarea
    assert '"260px"' in src
    # ...in the sidebar column, which comes before the content column whose
    # children (tab-content) are replaced on selection change.
    sidebar = src.index('className="paw-dash-sidebar"')
    content = src.index('className="paw-dash-content"')
    assert src.index(f'note_card("{module}")') < sidebar < content
