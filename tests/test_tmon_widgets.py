import pandas as pd
from dash import dcc, html, no_update

import TMonWidgets
from TMonWidgets import MultiSelector, TMonWidget


def test_get_value_from_url():
    url = "tab=dashboard&actor.name=John+Doe&object.id=https://simva.example/1"
    assert TMonWidget.get_value_from_url(url, "tab=") == "dashboard"
    assert TMonWidget.get_value_from_url(url, "actor.name=") == "John Doe"
    assert TMonWidget.get_value_from_url(url, "object.id=") == "https://simva.example/1"
    assert TMonWidget.get_value_from_url(url, "missing=") is None


def test_activity_name_of():
    previous = getattr(TMonWidgets, "sessionActivities", [])
    TMonWidgets.sessionActivities = [{"name": "Observation", "id": "123"}]
    try:
        assert TMonWidget.activity_name_of("123") == "Observation"
        assert TMonWidget.activity_name_of("other") == "other"
        TMonWidgets.sessionActivities = []
        assert TMonWidget.activity_name_of("123") == "123"
    finally:
        TMonWidgets.sessionActivities = previous


def test_hidden_activities_from_url():
    assert TMonWidget.hidden_activities_from_url("/dashboard/?hidden-activity=2,3") == ["2", "3"]
    assert TMonWidget.hidden_activities_from_url("/dashboard/?hidden-activity=2&x=1") == ["2"]
    assert TMonWidget.hidden_activities_from_url("/dashboard/") == []
    assert TMonWidget.hidden_activities_from_url(None) == []


def test_search_value_from_multi_selector_filters_options():
    df = pd.DataFrame({"object": ["Activity One", "activity two", "Other"]})
    filtered, options = MultiSelector.searchValueFromMultiSelector(df, "object", "activity", None)
    assert len(filtered) == 3
    assert [o["label"] for o in options] == ["Activity One", "activity two"]


def test_search_value_from_multi_selector_keeps_selected():
    df = pd.DataFrame({"object": ["Alpha", "Beta"]})
    filtered, options = MultiSelector.searchValueFromMultiSelector(df, "object", None, ["Beta"])
    assert filtered["object"].tolist() == ["Beta"]
    assert [o["value"] for o in options] == ["Beta", "Alpha"]


def test_search_value_from_multi_selector_no_search_no_selection():
    df = pd.DataFrame({"object": ["Alpha", "Beta"]})
    filtered, options = MultiSelector.searchValueFromMultiSelector(df, "object", None, None)
    assert len(filtered) == 2
    assert [o["value"] for o in options] == ["Alpha", "Beta"]


def _walk(component):
    """Yield a Dash component and everything nested in its children."""
    yield component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None:
        yield from _walk(children)


def test_header_matches_the_simva_style():
    header = TMonWidget.build_header()
    assert header.className == "header"
    assert header.style["position"] == "sticky"
    assert header.style["top"] == 0
    assert header.style["backgroundColor"] == TMonWidget.BRAND_ORANGE
    assert "boxShadow" in header.style
    sources = [child.src for child in _walk(header) if isinstance(child, html.Img)]
    assert sources[0].startswith("data:image/png;base64,")
    # The Contact us icon is an .ico, like in SIMVA's header.
    assert any(src.startswith("data:image/x-icon;base64,") for src in sources)
    texts = list(_texts(header))
    assert "Txmon - The xAPI Trace Monitor" in texts
    assert "Contact us" in texts


def test_header_brand_shows_full_name_and_links_home():
    for header in (TMonWidget.build_header(), TMonWidget.build_header(with_login=True)):
        links = [component for component in _walk(header) if isinstance(component, html.A)]
        home = [link for link in links if link.href == "https://tmon.external.test/"]
        assert len(home) == 1
        assert "Txmon - The xAPI Trace Monitor" in list(_texts(home[0]))


def test_header_account_controls_only_when_requested():
    plain_ids = [getattr(child, "id", None)
                 for child in _walk(TMonWidget.build_header())]
    assert "main-login" not in plain_ids
    assert "account-button" not in plain_ids
    assert "connection-status" not in plain_ids

    simva_ids = [getattr(child, "id", None)
                 for child in _walk(TMonWidget.build_header(with_login=True))]
    for expected in ("main-login", "login-logout-button", "account-button",
                     "login-logout", "account", "connection-status"):
        assert expected in simva_ids


def test_footer_stays_at_the_bottom():
    footer = TMonWidget.TMonFooter
    assert footer.style["position"] == "sticky"
    assert footer.style["bottom"] == 0
    # Pushes the footer down when the page content is shorter than the viewport.
    assert footer.style["marginTop"] == "auto"


def test_hidden_dashboard_does_not_rewrite_the_url():
    # A tile navigates to /simlet/<id>. The dashboard is hidden then, so writing
    # its relative `tab=...` query would resolve against that path and replace
    # the id with `tab=home_tab` instead of appending to it.
    assert TMonWidget.url_output({'display': 'none'}, 'tab=home_tab') is no_update
    assert TMonWidget.url_output(None, 'tab=home_tab') is no_update
    # Once the dashboard is open, the tab= is appended as a query parameter to
    # the current path instead of replacing the last path segment.
    assert TMonWidget.url_output(
        {'display': 'block'}, 'tab=home_tab',
        '/simlet/1/session/2/dashboard/ss') == '?tab=home_tab'
    # Existing search is replaced, not repeatedly appended to the pathname.
    assert TMonWidget.url_output(
        {'display': 'block'}, 'tab=home_tab',
        '/simlet/1/session/2/dashboard/ss?tab=home_tab?tab=grid') == '?tab=home_tab'


def _texts(component):
    """Yield every string written anywhere under a Dash component."""
    if isinstance(component, str):
        yield component
        return
    if component is None:
        return
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _texts(child)
    elif children is not None:
        yield from _texts(children)


# A real response from the SimVA `/simlets` endpoint, kept verbatim so the tile
# stays tied to the field names and shapes the API actually sends.
SIMLET_FROM_API = {
    "simlet_id": 1,
    "simlet_name": "test",
    "simlet_archived": False,
    "simlet_description": "",
    "sessions": [1],
    "groups": [1, 2],
    "tags": [{
        "tag_id": 1, "tag_name": "test", "tag_color": "#3b82f6",
        "tag_right": "READ",
        "createdAt": "2026-11-18T11:30:40.207Z",
        "updatedAt": "2026-11-18T11:30:40.207Z",
    }],
    "createdAt": "2026-11-18T10:24:54.201Z",
    "updatedAt": "2026-11-18T10:24:54.201Z",
    "current_user_id": 3,
    "current_user_username": "teacher",
    "current_user_permission": "FULL",
}


def test_simlet_tile_details_read_the_api_shape():
    assert TMonWidget.simlet_tile_details(SIMLET_FROM_API) == {
        "created": "2026/11/18",
        "updated": "2026/11/18",
        "sessions": 1,
        "groups": 2,
        "participants": 0,
        "tags": [{"name": "test", "color": "#3b82f6"}],
    }
    # The browser annotates each simlet with the count returned by
    # /simlets/<id>/groups/participants/count.
    counted = dict(SIMLET_FROM_API, participants_count=6)
    assert TMonWidget.simlet_tile_details(counted)["participants"] == 6
    # A simlet with no tags says so rather than showing an empty line.
    untagged = dict(SIMLET_FROM_API, tags=[])
    assert TMonWidget.simlet_tile_details(untagged)["tags"] == []


def test_simlet_tile_shows_the_metadata():
    grid = TMonWidget.render_simlet_tiles([SIMLET_FROM_API])
    texts = list(_texts(grid))
    for expected in ("test", "Created at: 2026/11/18", "Updated at: 2026/11/18",
                     "Sessions: 1", "Groups: 2", "Participants: 0", "Tags:"):
        assert expected in texts
    links = [component for component in _walk(grid) if isinstance(component, html.A)]
    assert [link.href for link in links] == ["/simlet/1"]


def test_simlet_tile_uses_legible_text_on_the_light_card():
    grid = TMonWidget.render_simlet_tiles([SIMLET_FROM_API])
    card = next(component for component in _walk(grid)
                if isinstance(component, html.Div)
                and (component.style or {}).get('backgroundColor') == TMonWidget.LIGHT_CARD)
    assert card.children[0].style['color'] == TMonWidget.DARK_BACKGROUND
    assert card.children[1].children[0].style['color'] == TMonWidget.TEXT_SECONDARY


def test_simlet_tile_tags_use_their_own_colours():
    grid = TMonWidget.render_simlet_tiles([SIMLET_FROM_API])
    chips = [component for component in _walk(grid)
             if isinstance(component, html.Span)
             and 'backgroundColor' in (getattr(component, 'style', None) or {})]
    assert [(chip.children, chip.style['backgroundColor']) for chip in chips] == [
        ('test', '#3b82f6')]
    assert chips[0].style['color'] == TMonWidget.TEXT_PRIMARY


def test_tag_text_color_switches_for_light_backgrounds():
    assert TMonWidget.tag_text_color('#3b82f6') == TMonWidget.TEXT_PRIMARY
    assert TMonWidget.tag_text_color('#ffff99') == TMonWidget.DARK_BACKGROUND
    assert TMonWidget.tag_text_color(None) == TMonWidget.TEXT_PRIMARY


def test_return_target_points_one_level_up():
    assert TMonWidget.return_target('/') is None
    assert TMonWidget.return_target(None) is None
    assert TMonWidget.return_target('/simlet/1') == '/'
    assert TMonWidget.return_target(
        '/simlet/1/session/11/dashboard/default') == '/simlet/1'
    assert TMonWidget.return_target('/dashboard/upload') == '/'
    assert TMonWidget.return_target('/1/11/Analysis/dashboard/tab=home_tab') == '/simlet/1'


def test_header_has_a_hidden_return_link():
    link = next(child for child in _walk(TMonWidget.TMonSimvaHeader)
                if getattr(child, 'id', None) == 'return-button')
    assert link.style['display'] == 'none'
    assert link.href == ''


def test_dashboard_tabs_are_vertical_with_svg_icons():
    tabs = next(component for component in _walk(TMonWidget.TMonBody)
                if getattr(component, 'id', None) == 't-mon-tabs')
    assert isinstance(tabs, dcc.Tabs)
    assert tabs.vertical is True
    assert tabs.value is None
    tab_ids = [tab.id for tab in tabs.children]
    # T-Mon no longer ships default dashboard tabs. HomePage is the only
    # built-in; the rest are user-defined pages.
    expected = {'dashboard-tab-home_tab', 'new-tab-add-tab'}
    assert set(tab_ids) == expected
    assert tab_ids[-1] == 'new-tab-add-tab'
    assert 'dashboard-tab-home_tab' in tab_ids
    for tab in tabs.children:
        if tab.id == 'new-tab-add-tab':
            continue
        icon, name = tab.label.children
        assert isinstance(icon, html.Img)
        assert icon.src.startswith('data:image/svg+xml;base64,')
        assert name.className == 'tab-name'


def test_graph_layout_controls_are_in_the_dashboard():
    ids = [getattr(child, 'id', None) for child in _walk(TMonWidget.TMonBody)]
    for expected in ('graph-layout', 'graph-rows', 'graph-columns', 'graph-page'):
        assert expected in ids


def _graph_content(count):
    return html.Div(html.Div(
        [html.H3('Visualisations')]
        + [dcc.Graph(id=f'graph-{i}') for i in range(count)]
    ))


def test_graph_layout_limits_twelve_graphs_per_page():
    content = _graph_content(20)
    grid = TMonWidget.arrange_graphs(content, 'grid', 2, 3, 1)
    assert grid.style['gridTemplateColumns'] == 'repeat(3, minmax(0, 1fr))'
    assert len([c for c in grid.children if isinstance(c, dcc.Graph)]) == 6
    second = TMonWidget.arrange_graphs(_graph_content(20), 'grid', 2, 3, 2)
    assert len([c for c in second.children if isinstance(c, dcc.Graph)]) == 6
    third = TMonWidget.arrange_graphs(_graph_content(20), 'grid', 2, 3, 3)
    assert len([c for c in third.children if isinstance(c, dcc.Graph)]) == 6
    fourth = TMonWidget.arrange_graphs(_graph_content(20), 'grid', 2, 3, 4)
    assert len([c for c in fourth.children if isinstance(c, dcc.Graph)]) == 2


def test_graph_layout_modes():
    one = TMonWidget.arrange_graphs(_graph_content(5), 'one', 3, 2, 1)
    assert len([c for c in one.children if isinstance(c, dcc.Graph)]) == 5
    vertical = TMonWidget.arrange_graphs(_graph_content(5), 'vertical', 3, 2, 1)
    assert len([c for c in vertical.children if isinstance(c, dcc.Graph)]) == 3
    assert vertical.style['gridTemplateColumns'] == 'repeat(1, minmax(0, 1fr))'
    horizontal = TMonWidget.arrange_graphs(_graph_content(5), 'horizontal', 3, 2, 1)
    assert len([c for c in horizontal.children if isinstance(c, dcc.Graph)]) == 2
    assert horizontal.style['gridTemplateColumns'] == 'repeat(2, minmax(0, 1fr))'


def test_graph_layout_counts_choose_visible_vertical_and_horizontal_graphs():
    vertical = TMonWidget.arrange_graphs(_graph_content(5), 'vertical', 4, 2, 1)
    horizontal = TMonWidget.arrange_graphs(_graph_content(5), 'horizontal', 3, 4, 1)
    assert len([c for c in vertical.children if isinstance(c, dcc.Graph)]) == 4
    assert len([c for c in horizontal.children if isinstance(c, dcc.Graph)]) == 4


def test_split_layout_uses_each_column_graph_count():
    split = TMonWidget.arrange_graphs(
        _graph_content(6), 'split', 3, 2, 1, split_columns=3,
        split_counts=[1, 3, 2])
    columns = [child for child in split.children if isinstance(child, html.Div)]
    assert len(columns) == 3
    assert [len(column.children) for column in columns] == [1, 3, 2]


def _empty_page_content():
    return html.Div([html.H3('My page')]
                    + TMonWidget.render_page_items(pd.DataFrame(), [], [],
                                                   'page:p1', False))


def _slots(grid):
    return [child for child in grid.children
            if isinstance(child, html.Button)
            and isinstance(getattr(child, 'id', None), dict)
            and child.id.get('type') == 'item-add-slot']


def test_one_layout_hides_add_slot_when_a_graph_is_present():
    content = html.Div(html.Div(
        [html.H3('Visualisations'), dcc.Graph(id='graph-1')]
        + TMonWidget.render_page_items(pd.DataFrame(), [], [],
                                       'page:p1', True)))

    grid = TMonWidget.arrange_graphs(content, 'one', 3, 2, 1)

    assert len([child for child in grid.children
                if isinstance(child, dcc.Graph)]) == 1
    assert _slots(grid) == []


def test_empty_page_shows_one_big_slot_for_one_layout_in_edit_mode():
    content = html.Div(html.Div(
        [html.H3('My page')] + TMonWidget.render_page_items(
            pd.DataFrame(), [], [], 'page:p1', True)))
    grid = TMonWidget.arrange_graphs(content, 'one', 3, 2, 1)
    slots = _slots(grid)
    assert len(slots) == 1
    assert slots[0].style['display'] == 'block'
    assert slots[0].style['width'] == '100%'
    assert slots[0].style['height'] == '180px'


def test_empty_page_hides_add_slot_outside_edit_mode():
    grid = TMonWidget.arrange_graphs(_empty_page_content(), 'one', 3, 2, 1)
    slots = _slots(grid)
    assert len(slots) == 1
    assert slots[0].style['display'] == 'none'
    assert grid.children[0].children == 'My page'


def test_title_spans_the_grid_above_a_four_slot_layout():
    grid = TMonWidget.arrange_graphs(_empty_page_content(), 'grid', 2, 2, 1)
    title = grid.children[0]
    assert getattr(title, 'children', None) == 'My page'
    assert title.style['gridColumn'] == '1 / -1'
    assert len(_slots(grid)) == 4
    assert grid.style['gridTemplateColumns'] == 'repeat(2, minmax(0, 1fr))'


def test_empty_page_shows_one_slot_per_layout_cell():
    grid = TMonWidget.arrange_graphs(_empty_page_content(), 'grid', 1, 2, 1)
    slots = _slots(grid)
    assert len(slots) == 2
    assert grid.style['gridTemplateColumns'] == 'repeat(2, minmax(0, 1fr))'
    # Unique ids: Dash must be able to tell which + was clicked.
    assert slots[0].id['index'] == 'page:p1|0'
    assert slots[1].id['index'] == 'page:p1|1'


def test_live_updates_live_in_the_footer_and_only_for_simva():
    footer_ids = [getattr(child, 'id', None)
                  for child in _walk(TMonWidget.TMonFooter)]
    for expected in ('live-updates-footer', 'lrs-poll-enabled', 'lrs-poll-rate',
                     'lrs-poll-count', 'lrs-poll-status'):
        assert expected in footer_ids
    content_ids = [getattr(child, 'id', None)
                   for child in _walk(TMonWidget.TMonBody)]
    # The controls are not beside the charts any more.
    assert 'lrs-poll-enabled' not in content_ids
    panel = next(child for child in _walk(TMonWidget.TMonFooter)
                 if getattr(child, 'id', None) == 'live-updates-footer')
    assert panel.style['display'] == 'none'
    assert TMonWidget.live_updates_style('/dashboard/upload') == {'display': 'none'}
    assert TMonWidget.live_updates_style('/') == {'display': 'none'}
    assert TMonWidget.live_updates_style('/simlet/1') == {'display': 'none'}
    assert TMonWidget.live_updates_style(
        '/simlet/1/session/11/dashboard/default')['display'] == 'flex'


def test_interpretation_log_is_visible_only_on_arrival():
    assert TMonWidget.show_interpretation_log_on_arrival(None) == {'display': 'block'}
    assert TMonWidget.show_interpretation_log_on_arrival('') == {'display': 'block'}
    assert TMonWidget.show_interpretation_log_on_arrival('progress_tab') == {
        'display': 'none'}


def test_dashboard_tabs_toggle_collapses_to_icons_only():
    assert TMonWidget.toggle_dashboard_tabs(0) == ('dashboard-tabs-full', '◀')
    assert TMonWidget.toggle_dashboard_tabs(1) == ('dashboard-tabs-compact', '▶')
    assert TMonWidget.toggle_dashboard_tabs(2) == ('dashboard-tabs-full', '◀')


def test_home_tab_is_always_present_in_the_tab_bar():
    for pages in ([], [{'id': 'mine', 'name': 'Mine'}]):
        for edit_mode in (False, True):
            tabs = TMonWidget.dashboard_tab_children(pages, edit_mode)
            home = [tab for tab in tabs if tab.value == 'home_tab']
            assert len(home) == 1
            assert 'HomePage' in str(home[0].label)


def test_session_dashboard_has_no_default_tab(monkeypatch):
    import dash
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'output-t-mon.style'}]})())
    # The URL has no `tab=` parameter, but the session dashboard still must not
    # fall back to HomePage.
    # A session URL with no dashboard name keeps the no-tab view.
    value, _ = TMonWidget.update_tab(
        {'display': 'block'}, None,
        '/simlet/1/session/11/dashboard/',
        '/simlet/1/session/11/dashboard/', '')
    assert value is None

    # An explicit `/dashboard/default` opens the default dashboard instead.
    value, _ = TMonWidget.update_tab(
        {'display': 'block'}, None,
        '/simlet/1/session/11/dashboard/default',
        '/simlet/1/session/11/dashboard/default', '')
    assert value == 'home_tab'


def test_update_tab_loads_simva_dashboard_from_full_url_and_query_tab(monkeypatch):
    import dash

    dashboard = {
        'version': 1,
        'active_tab': 'home_tab',
        'tabs': [{'id': 'imported-visualisations',
                  'name': 'Imported visualisations',
                  'charts': [
                      {'type': 'bar', 'x': 'timestamp',
                       'y': TMonWidget.COUNT_LABEL, 'aggregation': 'count'},
                      {'type': 'bar', 'x': 'authority.objectType',
                       'y': 'result.score.scaled', 'aggregation': 'count'},
                  ],
                  'filters': [],
                  'layout': {'graph-layout': 'one', 'graph-rows': 1,
                             'graph-columns': 1, 'graph-page': 1}}],
        'layout': {'graph-layout': 'one'},
    }
    calls = []
    monkeypatch.setattr(TMonWidget, 'load_dashboard',
                        lambda dashboard_id, simlet_id, session_id:
                        calls.append((dashboard_id, simlet_id, session_id)) or dashboard)
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'output-t-mon.style'}]})())

    full_path = '/simlet/1/session/1/dashboard/tt'
    selected_tab, command = TMonWidget.update_tab(
        {'display': 'block'}, None, '/dashboard/tab=home_tab', full_path,
        '', '?tab=page%3Aimported-visualisations')

    assert calls == [('tt', '1', '1')]
    assert selected_tab == 'page:imported-visualisations'
    assert command['config'] == dashboard

    # Apply the restored dashboard stores, then draw the selected page. This
    # guards against loading the right tab while leaving its charts out of the
    # dashboard-pages store (which would render only the + slots).
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'config-command.data'}]})())
    pages, _, _, _, _ = TMonWidget.update_page_state(
        None, None, None, None, None, None, {'display': 'block'}, command,
        None, None, None, selected_tab, None, None, None,
        None, None, None, None, None, None,
        [], [], [], None)
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'dashboard-pages.data'}]})())
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'timestamp': '2026-12-01T10:00:00Z',
         'authority': {'objectType': 'Agent'},
         'result': {'score': {'scaled': 0.75}}},
        {'timestamp': '2026-12-01T10:01:00Z',
         'authority': {'objectType': 'Agent'},
         'result': {'score': {'scaled': 0.9}}},
    ])
    _, content = TMonWidget.update_output(
        selected_tab, dashboard_pages=pages,
        app_path=full_path + '?tab=page%3Aimported-visualisations')
    assert len([node for node in _walk(content) if isinstance(node, dcc.Graph)]) == 2


def test_update_tab_reads_search_separately_and_unwinds_repeated_query_markers(monkeypatch):
    import dash

    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'output-t-mon.style'}]})())
    value, _ = TMonWidget.update_tab(
        {'display': 'block'}, None,
        '/simlet/1/session/1/dashboard/tt',
        '/simlet/1/session/1/dashboard/tt',
        '?tab=home_tab?tab=grid?tab=page%3Ap1')
    assert value == 'page:p1'


def test_upload_dashboard_never_shows_simlet_tiles(monkeypatch):
    import dash
    from dash import dcc
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 't-mon-tabs.value'}]})())
    statement = {
        'actor': {'name': 'Player'},
        'object': {'id': 'activity-1'},
        'verb': {'id': 'http://example.com/verb'},
    }
    monkeypatch.setattr(TMonWidgets, 'xapiData', [statement])
    monkeypatch.setattr(TMonWidgets, 'accepted_studies', [
        {'id': '1', 'name': 'a simlet'},
    ])
    result = TMonWidget.update_output(
        'home_tab',
        panel_style={'display': 'block'}, app_path='/dashboard/upload')
    links = [child for child in _walk(result[1]) if isinstance(child, dcc.Link)]
    anchors = [child for child in _walk(result[1]) if isinstance(child, html.A)]
    assert not links
    assert all(not str(getattr(link, 'href', '')).startswith('/simlet/')
               for link in anchors)


def test_custom_page_renders_saved_chart_without_add_slot_in_one_layout(monkeypatch):
    import dash

    # A restored dashboard-page change must redraw its persisted charts even
    # before statement data arrives; empty data must not turn the graph into +.
    monkeypatch.setattr(TMonWidgets, 'xapiData', [])
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'dashboard-pages.data'}]})())
    pages = [{'id': 'p1', 'name': 'Page', 'charts': [
        {'type': 'bar', 'x': 'actor.name', 'y': TMonWidget.COUNT_LABEL,
         'aggregation': 'count', 'position': 0}], 'filters': [],
        'layout': {'graph-layout': 'one'}}]

    _, content = TMonWidget.update_output(
        'page:p1', dashboard_pages=pages, edit_mode=True)

    assert any(isinstance(node, dcc.Graph) for node in _walk(content))
    assert not any(isinstance(node, html.Button)
                   and isinstance(getattr(node, 'id', None), dict)
                   and node.id.get('type') == 'item-add-slot'
                   for node in _walk(content))


def test_imported_page_charts_render_from_saved_page_with_dashboard_url(monkeypatch):
    import dash

    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'dashboard-pages.data'}]})())
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'timestamp': '2026-12-01T10:00:00Z',
         'authority': {'objectType': 'Agent'},
         'result': {'score': {'scaled': 0.75}},
         'verb': {'display': {'en': 'experienced'}}},
        {'timestamp': '2026-12-01T10:01:00Z',
         'authority': {'objectType': 'Agent'},
         'result': {'score': {'scaled': 0.9}},
         'verb': {'display': {'en': 'completed'}}},
    ])
    page = {
        'id': 'imported-visualisations', 'name': 'Imported visualisations',
        'charts': [
            {'type': 'bar', 'x': 'timestamp',
             'y': TMonWidget.COUNT_LABEL, 'aggregation': 'count', 'position': 0},
            {'type': 'bar', 'x': 'authority.objectType',
             'y': 'result.score.scaled', 'aggregation': 'count', 'position': 1},
            {'type': 'bar', 'x': 'verb.display.en',
             'y': TMonWidget.COUNT_LABEL, 'aggregation': 'count', 'position': 2,
             'title': 'ss', 'x_label': 'ss', 'y_label': 'sss'},
        ],
        'filters': [],
        'layout': {'graph-layout': 'vertical', 'graph-rows': 3,
                   'graph-columns': 1, 'graph-page': 1},
    }

    _, content = TMonWidget.update_output(
        'page:imported-visualisations',
        lrs_data_version=1, dashboard_pages=[page], edit_mode=False,
        graph_layout='vertical', graph_rows=3)

    graphs = [node for node in _walk(content) if isinstance(node, dcc.Graph)]
    assert len(graphs) == 3
    assert [graph.figure.layout.title.text for graph in graphs] == [
        'timestamp - number of statements',
        'number of statements of scaled by objectType',
        'ss',
    ]


def test_charts_render_in_persisted_position_order():
    charts = [
        {'type': 'bar', 'x': 'actor.name', 'y': TMonWidget.COUNT_LABEL,
         'aggregation': 'count', 'title': 'Second', 'position': 1},
        {'type': 'bar', 'x': 'actor.name', 'y': TMonWidget.COUNT_LABEL,
         'aggregation': 'count', 'title': 'First', 'position': 0},
    ]
    items = TMonWidget.render_page_items(
        pd.DataFrame({'actor.name': ['Ada']}), charts, [], 'page:p1')
    figures = [node.figure for node in _walk(html.Div(items))
               if isinstance(node, dcc.Graph)]
    assert [figure.layout.title.text for figure in figures] == ['First', 'Second']


def test_custom_page_saved_one_layout_is_not_overridden_by_stale_grid_controls(monkeypatch):
    import dash

    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 't-mon-tabs.value'}]})())
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'Ada'}, 'object': {'id': 'one'}},
    ])
    page = {'id': 'p1', 'name': 'Single chart', 'charts': [], 'filters': [],
            'layout': TMonWidget.page_layout_from_controls(
                'one', 3, 2, 3, 2, 2, [2, 2])}
    _, content = TMonWidget.update_output(
        'page:p1', dashboard_pages=[page], edit_mode=False,
        graph_layout='grid', graph_rows=3, graph_columns=2)

    assert content.style['gridTemplateColumns'] == 'repeat(1, minmax(0, 1fr))'
    slots = _slots(content)
    assert len(slots) == 1


def test_full_vertical_layout_hides_add_slot(monkeypatch):
    import dash

    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'dashboard-pages.data'}]})())
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'Ada'}, 'object': {'id': 'one'}},
    ])
    spec = {'type': 'bar', 'x': 'actor.name',
            'y': TMonWidget.COUNT_LABEL, 'aggregation': 'count'}
    page = {'id': 'p1', 'name': 'Vertical page',
            'charts': [dict(spec, position=index) for index in range(3)],
            'filters': [], 'layout': {'graph-layout': 'vertical', 'graph-rows': 3}}

    _, content = TMonWidget.update_output(
        'page:p1', dashboard_pages=[page], edit_mode=True)

    assert len([node for node in _walk(content) if isinstance(node, dcc.Graph)]) == 3
    assert _slots(content) == []


def test_layout_choice_uses_live_layout_during_editing(monkeypatch):
    import dash

    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 'graph-layout.value'}]})())
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'Ada'}, 'object': {'id': 'one'}},
    ])
    page = {'id': 'p1', 'name': 'Editing', 'charts': [], 'filters': [],
            'layout': TMonWidget.page_layout_from_controls(
                'grid', 3, 2, 3, 2, 2, [2, 2])}

    _, content = TMonWidget.update_output(
        'page:p1', dashboard_pages=[page], edit_mode=True,
        graph_layout='one', graph_rows=1, graph_columns=1)

    assert content.style['gridTemplateColumns'] == 'repeat(1, minmax(0, 1fr))'
    assert len(_slots(content)) == 1


def test_upload_dashboard_tab_shows_its_content(monkeypatch):
    import dash
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 't-mon-tabs.value'}]})())
    statement = {
        'actor': {'name': 'Player'},
        'object': {'id': 'activity-1',
                   'definition': {'type': 'https://w3id.org/xapi/seriousgames/'
                                          'activity-types/Screen'}},
        'verb': {'id': 'http://example.com/verb'},
    }
    monkeypatch.setattr(TMonWidgets, 'xapiData', [statement])
    result = TMonWidget.update_output(
        'page:upload-page',
        panel_style={'display': 'block'},
        dashboard_pages=[{'id': 'upload-page', 'name': 'Upload dashboard',
                          'charts': [], 'filters': []}],
        app_path='/dashboard/upload')
    assert result[0] is no_update  # local upload must not rewrite the URL
    texts = [child for child in _walk(result[1]) if isinstance(child, str)]
    assert any('Upload dashboard' in text for text in texts)
    assert not any('no tab selected' in text for text in texts)


def test_no_tab_state_shows_the_selection_and_a_hint(monkeypatch):
    import dash
    monkeypatch.setattr(
        dash, 'callback_context',
        type('Ctx', (), {'triggered': [{'prop_id': 't-mon-tabs.value'}]})())
    result = TMonWidget.update_output(
        None, panel_style={'display': 'block'},
        simlet_name='test', session_name='survey')
    content = result[1]
    texts = [child for child in _walk(content) if isinstance(child, str)]
    assert 'T-Mon Home Page.' in texts
    assert 'no tab selected, select one tab.' in texts


def test_default_page_shows_the_no_tab_message():
    content = TMonWidget.render_homepage_content()
    texts = [child for child in _walk(html.Div(content)) if isinstance(child, str)]
    assert 'no tab selected, select one tab.' in texts


def test_dashboard_header_names_the_selection():
    assert TMonWidget.update_dashboard_title(
        {'display': 'block'}, 'test', 'survey') == 'test / survey'
    assert TMonWidget.update_dashboard_title(
        {'display': 'block'}, html.Div(), html.Div()) == ''
    assert TMonWidget.update_dashboard_title(
        {'display': 'none'}, 'test', 'survey') == ''


def test_dashboard_layout_puts_content_to_the_right_of_the_tabs():
    def find(component, id):
        return next(c for c in _walk(component) if getattr(c, 'id', None) == id)

    body = TMonWidget.TMonBody
    header = find(body, 'dashboard-header')
    assert find(header, 'dashboard-title') is not None
    assert find(header, 'activity-filter-div') is not None
    tabs = find(body, 'dashboard-tabs-wrapper')
    content = find(body, 'dashboard-content')
    assert find(content, 'tabs-content') is not None
    assert find(content, 'content') is not None
    assert find(body, 'edit-floater') is not None
    # The sidebar and the content are siblings under one flex row.
    row = next(c for c in _walk(body)
               if isinstance(c, html.Div)
               and (getattr(c, 'style', None) or {}).get('display') == 'flex'
               and tabs in (c.children or []) and content in (c.children or []))
    assert row.style['display'] == 'flex'
