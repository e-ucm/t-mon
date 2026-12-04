"""Tests for ADR 0018: edit mode for tabs and visualisations."""
import dash
import pandas as pd
import pytest
from dash import dcc, html, no_update

import TMonWidgets
from TMonWidgets import I18n, TMonWidget
from TMonWidgets.ChartBuilder import (
    COUNT_LABEL, build_chart, decode_specs, describe, encode_spec, normalise_spec,
)
from TMonWidgets.PageConfig import build_document, parse_document, serialize


def _walk(component):
    yield component
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None:
        yield from _walk(children)
    label = getattr(component, 'label', None)
    if label is not None and label is not children:
        yield from _walk(label)


def _spec(**labels):
    data = {'type': 'bar', 'x': 'actor.name', 'y': COUNT_LABEL,
            'aggregation': 'count'}
    data.update(labels)
    return normalise_spec(data)


def _ctx(monkeypatch, prop_id, value=1):
    import dash

    class Ctx:
        triggered = [{'prop_id': prop_id, 'value': value}]

    monkeypatch.setattr(dash, 'callback_context', Ctx())


# --- graph labels as data --------------------------------------------------


def test_labels_are_kept_only_when_written():
    assert _spec() == {'type': 'bar', 'x': 'actor.name', 'y': COUNT_LABEL,
                       'aggregation': 'count'}
    spec = _spec(title='Players', x_label='Player', y_label='Count')
    assert spec['title'] == 'Players'
    assert spec['x_label'] == 'Player'
    assert spec['y_label'] == 'Count'


def test_describe_prefers_the_users_title():
    spec = _spec(title='My own title')
    assert describe(spec) == 'My own title'
    assert describe(_spec()) == 'name - number of statements'


def test_build_chart_applies_the_labels():
    df = pd.DataFrame({'actor.name': ['a', 'b'], 'score': [1, 2]})
    spec = normalise_spec({
        'type': 'bar', 'x': 'actor.name', 'y': 'score', 'aggregation': 'sum',
        'title': 'Score by player', 'x_label': 'Player', 'y_label': 'Points',
    })
    figure = build_chart(df, spec)
    assert figure.layout.title.text == 'Score by player'
    assert figure.layout.xaxis.title.text == 'Player'
    assert figure.layout.yaxis.title.text == 'Points'


def test_labels_travel_in_a_link_without_breaking_it():
    spec = _spec(title='A | B, C & D', x_label='X, axis', y_label='Y|axis')
    encoded = encode_spec(spec)
    assert decode_specs(encoded) == [spec]
    # Links and configs without labels keep the old four-field shape.
    assert encode_spec(_spec()) == f'bar|actor.name|-|count'
    assert decode_specs('bar|actor.name|-|count') == [_spec()]


def test_config_documents_keep_labels_on_the_active_tab():
    spec = _spec(title='Labelled')
    page = {"id": "page-1", "name": "Page", "charts": [], "filters": []}
    document = build_document(charts=[spec], pages=[page], active_tab="page:page-1")
    parsed = parse_document(serialize(document))
    assert parsed['tabs'][0]['charts'] == [spec]


# --- layout exposes edit-mode controls ------------------------------------


def test_layout_exposes_edit_mode_controls():
    ids = [getattr(child, 'id', None) for child in _walk(TMonWidget.TMonBody)]
    for expected in (
        'edit-mode', 'edit-toggle', 'edit-floater', 'edit-floater-mode',
        'edit-floater-target', 'edit-floater-create', 'edit-floater-pages',
        'edit-floater-layout-section', 'edit-floater-config',
        'edit-page-button', 'edit-config-button',
        'edit-floater-close', 'item-edit-index', 'tab-remove-pending',
        'new-tab-add', 'item-title', 'item-xlabel', 'item-ylabel', 'item-y',
        'item-aggregation', 'item-labels-div', 'tab-remove-confirm-modal',
        'tab-remove-confirm', 'tab-remove-cancel',
    ):
        assert expected in ids, expected


def test_new_tab_is_shown_in_edit_mode_and_custom_tabs_get_remove():
    pages = [{'id': 'p1', 'name': 'My page', 'charts': [], 'filters': []}]
    view = TMonWidget.dashboard_tab_children(pages)
    edit = TMonWidget.dashboard_tab_children(pages, edit_mode=True)
    ids_view = [getattr(node, 'id', None) for tab in view for node in _walk(tab)]
    ids_edit = [getattr(node, 'id', None) for tab in edit for node in _walk(tab)]
    assert not any(isinstance(i, dict) and i.get('type') == 'tab-remove' for i in ids_view)
    assert any(isinstance(i, dict) and i.get('type') == 'tab-remove'
               and i.get('index') == 'p1' for i in ids_edit)
    # The new-tab + stays last, after the page that was just added.
    assert edit[-1].value == '__new_tab__'
    assert view[-1].value == '__new_tab__'
    # Built-in tabs are never removable, in either mode.
    builtin = [tab for tab in edit if getattr(tab, 'value', '') != 'page:p1']
    builtin_ids = [getattr(node, 'id', None) for tab in builtin for node in _walk(tab)]
    assert not any(isinstance(i, dict) and i.get('type') == 'tab-remove'
                   for i in builtin_ids)


def test_rendered_items_have_edit_controls_only_in_edit_mode():
    df = pd.DataFrame({'actor.name': ['a', 'b']})
    view = TMonWidget.render_page_items(df, [_spec()], [], 'page:p1', False)
    edit = TMonWidget.render_page_items(df, [_spec()], [], 'page:p1', True)

    def styles(items):
        return [(getattr(node, 'id', None), getattr(node, 'style', None))
                for item in items for node in _walk(item)]

    view_ids = [identifier for identifier, _ in styles(view)]
    edit_ids = [identifier for identifier, _ in styles(edit)]
    assert any(isinstance(i, dict) and i.get('type') == 'item-edit' for i in view_ids)
    assert any(isinstance(i, dict) and i.get('type') == 'item-edit' for i in edit_ids)
    view_slot = [style for identifier, style in styles(view)
                 if isinstance(identifier, dict)
                 and identifier.get('type') == 'item-add-slot'][0]
    edit_slot = [style for identifier, style in styles(edit)
                 if isinstance(identifier, dict)
                 and identifier.get('type') == 'item-add-slot'][0]
    assert view_slot['display'] == 'none'
    assert edit_slot['display'] == 'block'


# --- callbacks -------------------------------------------------------------


def test_page_state_arguments_follow_dash_input_then_state_order():
    """Dash calls with every Input first; a State must never land in n_clicks."""
    import inspect

    params = list(inspect.signature(TMonWidget.update_page_state).parameters)
    assert len(params) == 49
    assert params[:11] == [
        'page_add_n', 'page_rename_n', 'page_delete_n', 'item_add_n',
        'item_remove_n', 'filter_values', 'panel_style', 'config_command',
        'tab_remove_clicks', 'confirm_remove_n', 'new_tab_n',
    ]
    assert params[11:25] == [
        'tab', 'target', 'page_name', 'page_icon', 'item_kind', 'item_chart_type',
        'item_column', 'item_game', 'item_target', 'item_mode',
        'pages', 'charts', 'filters', 'pathname',
    ]


def test_edit_toggle_only_switches_edit_mode(monkeypatch):
    _ctx(monkeypatch, 'edit-toggle.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        1, 0, 0, 0, [], [], 0, 0, [], [], 0, None, 0, False)
    enabled, label, page_style, config_style, \
        tab_style, floater_style, mode, target, edit, kind = result
    assert enabled is True
    assert label == I18n.t('edit.mode.disable')
    assert tab_style['display'] == 'block'
    # Edit reveals the other controls; it does NOT open the floater.
    assert floater_style['display'] == 'none'
    assert mode is None
    assert edit is None

    result = TMonWidget.toggle_edit_floater(
        1, 0, 0, 0, [], [], 0, 0, [], [], 0, None, 0, True)
    enabled, label, page_style, config_style, \
        tab_style, floater_style, mode, target, edit, kind = result
    assert enabled is False
    assert label == I18n.t('edit.mode.enable')
    assert tab_style['display'] == 'none'
    assert floater_style['display'] == 'none'
    assert mode is None


def test_close_only_closes_the_floater(monkeypatch):
    _ctx(monkeypatch, 'edit-floater-close.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 1, 0, 0, [], [], 0, 0, [], [], 0, None, 0, True)
    assert result[0] is True  # still in edit mode; Edit/Done exits it
    assert result[5]['display'] == 'none'
    assert result[5]['position'] == 'fixed'
    assert result[6] is None


def test_section_buttons_open_their_own_panel(monkeypatch):
    for button, values, expected in (
        ('edit-page-button.n_clicks', (1, 0), 'edit-page'),
        ('edit-config-button.n_clicks', (0, 1), 'config'),
    ):
        _ctx(monkeypatch, button)
        result = TMonWidget.toggle_edit_floater(
            0, 0, *values, [], [], 0, 0, [], [], 0, None, 0, False)
        assert result[0] is True
        assert result[4]['display'] == 'block'
        assert result[5]['display'] == 'flex'
        assert result[5]['position'] == 'fixed'
        assert result[6] == expected


def test_submit_new_page_closes_the_floater(monkeypatch):
    _ctx(monkeypatch, 'page-add.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [], 0, 0, [], [], 0, 'page:p1', 1, True)
    assert result[5]['display'] == 'none'
    assert result[6] is None


def test_new_tab_opens_the_combined_page_panel(monkeypatch):
    _ctx(monkeypatch, 'new-tab-add.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [], 0, 0, [], [], 1, None, 0, True)
    assert result[5]['display'] == 'flex'
    assert result[6] == 'new-page'


def test_add_slot_targets_a_selected_grid_cell(monkeypatch):
    _ctx(monkeypatch, '{"index":"page:p1|3","type":"item-add-slot"}.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [0, 0, 0, 1], [], 0, 0, [], [], 0, 'page:p1', 0, True)
    assert result[7] == 'page:p1|3'


def test_chart_and_filter_slots_open_their_own_form_modes(monkeypatch):
    _ctx(monkeypatch, '{"index":"page:p1","type":"item-add-slot"}.n_clicks')
    chart = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [1], [], 0, 0, [], [], 0, 'page:p1', 0, True)
    assert chart[9] == 'bar'

    _ctx(monkeypatch, '{"index":"p1","type":"filter-add-slot"}.n_clicks')
    filter_form = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [1], 0, 0, [], [], 0, 'page:p1', 0, True)
    assert filter_form[9] == 'filter-multi'


def test_filter_form_exposes_only_filter_mode_options():
    options = TMonWidget.update_item_kind_options(None, 'filter-multi')
    assert [option['value'] for option in options] == [
        'filter-multi', 'filter-single']
    chart_options = TMonWidget.update_item_kind_options(None, 'bar')
    assert all(option['value'] not in ('filter-multi', 'filter-single')
               for option in chart_options)


def test_add_and_edit_titles_match_the_item_type():
    assert TMonWidget.update_item_modal_title(None, 'bar') == (
        I18n.t('visual.add_visualisation'), I18n.t('visual.add_visualisation'))
    assert TMonWidget.update_item_modal_title(None, 'filter-single') == (
        I18n.t('filter.add'), I18n.t('filter.add'))
    assert TMonWidget.update_item_modal_title(
        {'index': 'filter:p1:0'}, 'filter-multi') == (
            I18n.t('edit.filter'), I18n.t('edit.filter'))
    assert TMonWidget.update_item_modal_title(
        {'index': 'chart:0'}, 'bar') == (
            I18n.t('edit.visualisation'), I18n.t('edit.visualisation'))


def test_filter_hidden_values_are_only_visible_when_hidden_is_selected(monkeypatch):
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'a'}, 'object': {'id': 'x'}},
    ])
    visible = TMonWidget.update_item_modal_fields(
        'filter-multi', None, {'display': 'block'}, [], 'actor.name', [],
        floater_mode='create')
    assert visible[14] == {'display': 'none'}  # visualisation fields
    assert visible[15] == {'display': 'block'}  # filter fields
    assert visible[16] == {'display': 'block'}  # Hidden checkbox
    assert visible[17] == {'display': 'none'}  # fixed values hidden until checked
    assert visible[18] is True  # multi-select values

    hidden = TMonWidget.update_item_modal_fields(
        'filter-single', None, {'display': 'block'}, [], 'actor.name', ['hidden'],
        floater_mode='create')
    assert hidden[16] == {'display': 'block'}
    assert hidden[17] == {'display': 'block'}
    assert hidden[18] is False  # single-select values


def test_new_slots_appearing_do_not_open_the_create_panel(monkeypatch):
    # Rendering a new page adds new + slots to an ALL input. A stale click on
    # another slot must not make Dash think one of the new ones was pressed.
    class Ctx:
        triggered = [{
            'prop_id': '{"index":"page:new|0","type":"item-add-slot"}.n_clicks',
            'value': 0,
        }]

    from dash.exceptions import PreventUpdate

    monkeypatch.setattr(dash, 'callback_context', Ctx())
    with pytest.raises(PreventUpdate):
        TMonWidget.toggle_edit_floater(
            0, 0, 0, 0, [1, 0], [], 0, 0, [], [], 0, 'page:new', 0, True)


def test_switching_tabs_does_not_show_the_floater(monkeypatch):
    _ctx(monkeypatch, 't-mon-tabs.value')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [], 0, 0, [], [], 0, 'page:p2', 0, True)
    assert result[0] is True  # edit mode unchanged
    assert result[5]['display'] == 'none'
    assert result[6] is None


def test_cancel_closes_the_floater(monkeypatch):
    _ctx(monkeypatch, 'item-cancel.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [], 1, 0, [], [], 0, None, 0, True)
    assert result[0] is True  # still in edit mode
    assert result[5]['display'] == 'none'
    assert result[5]['position'] == 'fixed'
    assert result[6] is None


def test_close_wins_even_when_another_input_triggered_too(monkeypatch):
    class Ctx:
        triggered = [
            {'prop_id': '{"index":"page:p1","type":"item-add-slot"}.n_clicks'},
            {'prop_id': 'edit-floater-close.n_clicks'},
        ]

    monkeypatch.setattr(dash, 'callback_context', Ctx())
    result = TMonWidget.toggle_edit_floater(
        0, 1, 0, 0, [1], [], 0, 0, [], [], 0, None, 0, True)
    assert result[5]['display'] == 'none'
    assert result[6] is None


def test_floater_shows_only_the_panel_for_its_mode():
    for mode, active in (('create', 'create'), ('pages', 'pages'),
                         ('layout', 'pages'), ('new-page', 'pages'),
                         ('edit-page', 'pages'), ('config', 'config')):
        result = TMonWidget.render_edit_floater_panels(mode)
        styles = result[:3]
        assert len(styles) == 3
        assert styles[('create', 'pages', 'config').index(active)]['display'] == 'block'
        assert all(s['display'] == 'none' for i, s in enumerate(styles)
                   if i != ('create', 'pages', 'config').index(active))


def test_page_editor_label_depends_on_create_or_edit_context():
    new_page = TMonWidget.render_edit_floater_panels('new-page', 'page:old', [
        {'id': 'old', 'name': 'Existing', 'charts': [], 'filters': []},
    ])
    assert new_page[3] == I18n.t('page.new')
    assert new_page[4]['display'] == 'inline-block'
    assert new_page[5]['display'] == 'none'
    assert new_page[6]['display'] == 'none'

    edit_page = TMonWidget.render_edit_floater_panels('edit-page', 'page:old', [
        {'id': 'old', 'name': 'Existing', 'charts': [], 'filters': []},
    ])
    assert edit_page[3] == I18n.t('page.edit')
    assert edit_page[4]['display'] == 'none'
    assert edit_page[5]['display'] == 'inline-block'
    assert edit_page[6]['display'] == 'inline-block'


def test_page_icon_selector_displays_translated_icon_images():
    panel = TMonWidget.edit_floater_pages_panel()
    icons = [node for node in _walk(panel)
             if isinstance(node, html.Button)
             and isinstance(getattr(node, 'id', None), dict)
             and node.id.get('type') == 'page-icon-option']
    assert len(icons) == 9
    assert all(node.children.src.startswith('data:image/svg+xml;base64,')
               for node in icons)
    assert all(node.children.title for node in icons)


def test_layout_choices_show_visual_previews():
    preview = TMonWidget.layout_preview('grid')
    rows = preview.children
    assert len(rows) == 3
    assert all(len(row.children) == 2 for row in rows)
    assert len(TMonWidget.layout_preview('horizontal').children[0].children) == 2


def test_layout_choice_click_selects_layout(monkeypatch):
    _ctx(monkeypatch, '{"index":"grid","type":"layout-choice"}.n_clicks')
    assert TMonWidget.select_graph_layout([0, 0, 0, 1, 0]) == 'grid'


def test_icon_selection_updates_icon_store_and_existing_page(monkeypatch):
    icon = TMonWidget.PAGE_ICON_OPTIONS[1][0]
    import json
    _ctx(monkeypatch,
         json.dumps({'index': icon, 'type': 'page-icon-option'}) + '.n_clicks')
    pages = [{'id': 'p1', 'name': 'Page', 'icon': TMonWidget.DEFAULT_TAB_ICON_PATH,
              'charts': [], 'filters': []}]
    selected, updated_pages = TMonWidget.select_page_icon([1], 'edit-page', pages,
                                                          'page:p1')
    assert selected == icon
    assert updated_pages[0]['icon'] == icon
    assert pages[0]['icon'] == TMonWidget.DEFAULT_TAB_ICON_PATH


def test_page_name_is_prefilled_only_on_editor_context_changes():
    pages = [{'id': 'p1', 'name': 'Existing page', 'icon':
              TMonWidget.DEFAULT_TAB_ICON_PATH, 'charts': [], 'filters': []}]
    assert TMonWidget.prefill_page_name('edit-page', 'page:p1', pages) == 'Existing page'
    assert TMonWidget.prefill_page_name('edit-page', 'page:missing', pages) == ''
    assert TMonWidget.prefill_page_name('new-page', 'page:p1', pages) == ''
    assert TMonWidget.prefill_page_name('create', 'page:p1', pages) is no_update


def test_layout_controls_are_specific_to_selected_layout():
    controls = TMonWidget.render_edit_floater_panels(
        'new-page', layout='grid', split_columns=3)
    assert controls[7][0]['border'].endswith('#078493')
    assert controls[8] == I18n.t('page.layout.choose')
    assert controls[9][0]['display'] == 'inline-block'
    assert controls[10][3]['border'].endswith('#078493')
    assert controls[11] == {'display': 'none'}
    assert controls[12] == {'display': 'none'}
    assert controls[13] == {'display': 'block'}
    assert controls[14] == {'display': 'none'}


def test_each_section_panel_holds_its_controls():
    def find(component, id):
        for node in _walk(component):
            node_id = getattr(node, 'id', None)
            if node_id == id or (isinstance(node_id, dict)
                                 and (node_id.get('index') == id
                                      or node_id.get('type') == id)):
                return node
        return None

    panels = {
        'edit-floater-pages': ('page-name-input', 'page-icon-input', 'page-add',
                               'page-rename', 'page-delete', 'page-icon-options',
                               'page-layout-title'),
        'edit-floater-layout-section': ('graph-layout', 'graph-rows', 'graph-columns',
                                'graph-page', 'graph-vertical-count',
                                'graph-horizontal-count', 'graph-split-columns',
                                'graph-split-counts'),
        'edit-floater-config': ('config-name-input', 'config-save', 'config-load',
                                'config-export', 'config-import'),
    }
    for panel_id, controls in panels.items():
        panel = find(TMonWidget.TMonBody, panel_id)
        assert panel is not None, panel_id
        if panel_id != 'edit-floater-layout-section':
            assert panel.style['display'] == 'none'
        for control in controls:
            assert find(panel, control) is not None, control



def test_tab_remove_asks_before_removing(monkeypatch):
    _ctx(monkeypatch, '{"index":"p1","type":"tab-remove"}.n_clicks')
    pending, style = TMonWidget.handle_tab_remove_request([1], 0, 0, None)
    assert pending == 'p1'
    assert style['display'] == 'block'
    _ctx(monkeypatch, 'tab-remove-confirm.n_clicks')
    assert TMonWidget.handle_tab_remove_request([1], 1, 0, 'p1') == (
        None, {'display': 'none'})


def test_edit_button_opens_the_floater_create_panel_for_an_existing_item(monkeypatch):
    _ctx(monkeypatch, '{"index":"chart:0","type":"item-edit"}.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [], 0, 0, [1], [], 0, 'page:p1', 0, True)
    assert result[5]['display'] == 'flex'
    assert result[6] == 'create'
    assert result[7] == 'page:p1'
    assert result[8] == {'index': 'chart:0'}


def test_add_slot_switches_the_floater_to_create_mode(monkeypatch):
    _ctx(monkeypatch, '{"index":"page:p1","type":"item-add-slot"}.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [1], [], 0, 0, [], [], 0, 'page:p1', 0, True)
    assert result[6] == 'create'
    assert result[7] == 'page:p1'
    assert result[8] is None


def test_layout_slot_click_targets_its_page(monkeypatch):
    _ctx(monkeypatch,
         '{"index":"page:p1|1","type":"item-add-slot"}.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [1], [], 0, 0, [], [], 0, None, 0, True)
    assert result[6] == 'create'
    assert result[7] == 'page:p1|1'
    assert result[8] is None


def test_player_and_activity_general_filters_are_only_on_xapi_data(monkeypatch):
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'a'}, 'object': {'id': 'x'},
         'verb': {'id': 'http://example.com/verb'}},
    ])
    for tab, expected in (('xapi_data', {'player', 'activity'}),
                          ('home_tab', set())):
        bar = TMonWidget.render_top_filter_bar(
            tab, [], [], {}, [], None, False, {'display': 'block'})
        ids = [getattr(node, 'id', None) for node in _walk(bar)]
        found = {identifier.get('index') for identifier in ids
                 if isinstance(identifier, dict)
                 and identifier.get('type') == 'definition-filter'}
        assert found == expected


def test_activity_filters_are_visible_only_on_xapi_data(monkeypatch):
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'context': {'contextActivities': {'grouping': [
            {'id': 'http://example.com/api/activities/1'}]}}},
        {'context': {'contextActivities': {'grouping': [
            {'id': 'http://example.com/api/activities/2'}]}}},
    ])
    buttons, style, _ = TMonWidget.render_activity_filter([], None, 'xapi_data')
    assert len(buttons) == 2
    assert style == {'display': 'block'}

    for tab in ('home_tab', 'page:p1', None):
        buttons, style, info = TMonWidget.render_activity_filter([], None, tab)
        assert buttons == []
        assert style == {'display': 'none'}
        assert info == ''


def test_edit_page_button_is_hidden_on_home_and_xapi_tabs(monkeypatch):
    for tab in ('home_tab', 'xapi_data'):
        _ctx(monkeypatch, 'edit-toggle.n_clicks')
        result = TMonWidget.toggle_edit_floater(
            1, 0, 0, 0, [], [], 0, 0, [], [], 0, tab, 0, False)
        assert result[2] == {'display': 'none'}

    _ctx(monkeypatch, 'edit-toggle.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        1, 0, 0, 0, [], [], 0, 0, [], [], 0, 'page:p1', 0, False)
    assert result[2] == {'marginLeft': '6px'}


def test_top_bar_shows_all_filters_and_the_filter_add_slot(monkeypatch):
    from TMonWidgets.MultiSelector import normalise_filter

    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'a'}, 'object': {'id': 'x'},
         'verb': {'id': 'http://example.com/verb'}},
    ])
    filters = [normalise_filter({'column': 'actor.name', 'mode': 'single'})]
    pages = [{'id': 'p1', 'name': 'Page', 'charts': [], 'filters': filters}]
    bar = TMonWidget.render_top_filter_bar(
        'page:p1', pages, [], {}, [], None, True, {'display': 'block'})
    ids = [getattr(node, 'id', None) for node in _walk(bar)]
    assert {'type': 'page-filter', 'index': 'page:p1:0'} in ids
    assert {'type': 'filter-add-slot', 'index': 'page:p1'} in ids


def test_filter_add_slot_is_hidden_at_the_total_limit(monkeypatch):
    from TMonWidgets.MultiSelector import MAX_TOTAL_FILTERS, normalise_filter

    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'a'}, 'object': {'id': 'x'},
         'verb': {'id': 'http://example.com/verb'}},
    ])
    # A page with enough filters to reach the total limit
    filters = [normalise_filter({'column': 'actor.name', 'mode': 'single'})
               for _ in range(MAX_TOTAL_FILTERS)]
    bar = TMonWidget.render_top_filter_bar(
        'page:p1', [{'id': 'p1', 'name': 'Page', 'charts': [], 'filters': filters}],
        filters, {}, [], None, True, {'display': 'block'})
    ids = [getattr(node, 'id', None) for node in _walk(bar)]
    assert not any(isinstance(i, dict) and i.get('type') == 'filter-add-slot'
                   for i in ids)


def test_add_filter_is_rejected_at_the_total_limit(monkeypatch):
    from TMonWidgets.MultiSelector import MAX_TOTAL_FILTERS, normalise_filter

    _ctx(monkeypatch, 'item-add.n_clicks')
    # A page at the total filter limit rejects an additional filter
    filters = [normalise_filter({'column': 'actor.name', 'mode': 'single'})
               for _ in range(MAX_TOTAL_FILTERS)]
    result = TMonWidget.update_page_state(
        None, None, None, 1, None, None, {'display': 'block'}, None,
        None, None, None, 'page:p1', None, None, None,
        'filter-multi', None, 'actor.name', None, None, None,
        [{'id': 'p1', 'name': 'Page', 'charts': [], 'filters': filters}], [], [], None)
    assert len(result[0][0]['filters']) == MAX_TOTAL_FILTERS
    assert result[3] == I18n.t('visual.max_filters')


def test_filter_add_slot_opens_create_panel_with_a_filter(monkeypatch):
    _ctx(monkeypatch,
         '{"index":"p1","type":"filter-add-slot"}.n_clicks')
    result = TMonWidget.toggle_edit_floater(
        0, 0, 0, 0, [], [1], 0, 0, [], [], 0, 'page:p1', 0, True)
    assert result[6] == 'create'
    assert result[7] == 'page:p1'
    assert result[8] is None
    assert result[9] == 'filter-multi'


def test_filter_edit_does_not_prefill_filter_metadata():
    pages = [
        {'id': 'p1', 'name': 'First', 'charts': [], 'filters': [
            {'column': 'actor.name', 'mode': 'single', 'values': ['a'],
             'name': 'Player', 'hidden': True, 'target_tab': 'p2'},
        ]},
        {'id': 'p2', 'name': 'Second', 'charts': [], 'filters': []},
    ]
    options = [{'label': 'First', 'value': 'p1'},
               {'label': 'Second', 'value': 'p2'}]
    edited = TMonWidget.prefill_item_modal(
        {'index': 'filter:p1:0'}, 'filter-single', 'page:p1', [], [], pages,
        tab_options=options)
    assert edited[0] == 'filter-single'
    assert edited[1] is None
    assert edited[8:] == ('', [], None, [])
    fresh = TMonWidget.prefill_item_modal(
        None, 'filter-multi', 'page:p2', [], [], pages, tab_options=options)
    assert fresh[10] == 'p2'


def test_filter_apply_to_only_offers_tabs_present_on_dashboard(monkeypatch):
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'Ada'}, 'object': {'id': 'one'}},
    ])
    monkeypatch.setattr(TMonWidget, 'DASHBOARD_DEFINITION', {
        'tabs': [{'id': 'missing', 'title': 'Not on this dashboard'}],
    })
    result = TMonWidget.update_item_modal_fields(
        'filter-multi', None, {'display': 'block'}, [
            {'id': 'p1', 'name': 'Current tab'},
        ])

    assert result[19] == [{'label': 'Current tab', 'value': 'p1'}]


def test_chart_editor_preview_uses_current_form_fields(monkeypatch):
    monkeypatch.setattr(TMonWidgets, 'xapiData', [
        {'actor': {'name': 'Ada'}, 'object': {'id': 'one'}},
        {'actor': {'name': 'Grace'}, 'object': {'id': 'two'}},
    ])
    result = TMonWidget.update_item_modal_fields(
        'bar', None, {'display': 'block'}, [], 'actor.name', [],
        title='Players', floater_mode='create')

    preview = result[-1]
    assert any(isinstance(node, dcc.Graph) for node in _walk(html.Div(preview)))
    assert preview[1].figure.layout.title.text == 'Players'


def test_popup_is_prefilled_with_the_graph_and_its_labels():
    spec = _spec(title='Title', x_label='X', y_label='Y')
    result = TMonWidget.prefill_item_modal(
        {'index': 'chart:0'}, None, 'page:p1', [spec], [], [])
    assert result[0] == 'bar'
    assert result[1] == 'actor.name'
    assert result[3:6] == ('Title', 'X', 'Y')


def test_new_page_layout_uses_selected_orientation_and_counts():
    vertical = TMonWidget.page_layout_from_controls(
        'vertical', 2, 3, 4, 5, 2, [2, 2])
    horizontal = TMonWidget.page_layout_from_controls(
        'horizontal', 2, 3, 4, 5, 2, [2, 2])

    assert (vertical['graph-rows'], vertical['graph-columns']) == (4, 1)
    assert (horizontal['graph-rows'], horizontal['graph-columns']) == (1, 5)


def test_reload_restores_complete_active_page_layout(monkeypatch):
    _ctx(monkeypatch, 't-mon-tabs.value')
    config = {
        'active_tab': 'page:p1',
        'layout': {'graph-layout': 'one'},
        'tabs': [{
            'id': 'p1', 'name': 'Page', 'charts': [], 'filters': [],
            'layout': {
                'graph-layout': 'vertical', 'graph-rows': 4,
                'graph-columns': 1, 'graph-vertical-count': 4,
            },
        }],
    }

    restored = TMonWidget.apply_config_layout(
        None, 'page:p1', config['tabs'])

    assert restored[:7] == ('vertical', 4, 1, 1, 4, 2, 2)
    assert restored[7] == [2, 2]


def test_update_tab_loads_dashboard_from_outer_simva_url(monkeypatch):
    _ctx(monkeypatch, 'output-t-mon.style')
    loaded = {}

    def load(dashboard_id, simlet_id, session_id=None):
        loaded.update(dashboard=dashboard_id, simlet=simlet_id, session=session_id)
        return {
            'active_tab': 'page:saved',
            'tabs': [{'id': 'saved', 'name': 'Saved', 'layout': {
                'graph-layout': 'vertical', 'graph-rows': 4,
            }}],
        }

    monkeypatch.setattr(TMonWidget, 'load_dashboard', load)
    selected, command = TMonWidget.update_tab(
        {'display': 'block'}, None, '/dashboard/tab=page%3Asaved',
        '/simlet/17/session/23/dashboard/default')

    assert loaded == {'dashboard': 'default', 'simlet': '17', 'session': '23'}
    assert selected == 'page:saved'
    assert command['config']['tabs'][0]['layout']['graph-rows'] == 4


def test_new_tab_is_saved_to_the_active_dashboard_and_survives_reload(
        monkeypatch, tmp_path):
    from TMonWidgets.PageConfig import load_dashboard

    monkeypatch.setenv('TMON_DASHBOARD_ROOT', str(tmp_path))
    _ctx(monkeypatch, 'page-add.n_clicks')

    result = TMonWidget.update_page_state(
        1, None, None, None, None, None, {'display': 'block'}, None,
        None, None, 0, 'home_tab', None, 'New tab', None,
        None, None, None, None, None, None,
        [], [], [], None, None,
        # The nested dashboard Location can still have an internal-only path;
        # the outer URL is the active dashboard's authoritative identity.
        app_path='/simlet/17/session/23/dashboard/default',
        dashboard_pathname='/dashboard/tab=home_tab',
        graph_layout='vertical', graph_rows=3, graph_columns=2,
        vertical_count=4, horizontal_count=5)

    saved = load_dashboard('default', '17', '23')
    assert saved['tabs'][0]['name'] == 'New tab'
    assert saved['tabs'][0]['layout']['graph-layout'] == 'vertical'
    assert saved['tabs'][0]['layout']['graph-columns'] == 1
    assert load_dashboard('default', '17') is None
    assert result[3] == I18n.t('dashboard.saved')


def test_new_tab_opens_form_but_only_submit_creates_page(monkeypatch):
    _ctx(monkeypatch, 'new-tab-add.n_clicks')
    result = TMonWidget.update_page_state(
        None, None, None, None, None, None,
        {'display': 'block'}, None, None, None, 1,
        'page:p1', None, 'From the tab',
        None, None, None, None, None, None,
        [], [], [], None, None)
    assert result[0] == []

    _ctx(monkeypatch, 'page-add.n_clicks')
    pages, _, _, _, selected_tab = TMonWidget.update_page_state(
        1, None, None, None, None, None,
        {'display': 'block'}, None, None, None, 0,
        'page:p1', None, 'From the tab',
        None, None, None, None, None, None,
        [], [], [], None, None)
    assert len(pages) == 1
    assert pages[0]['name'] == 'From the tab'
    assert pages[0]['charts'] == []
    assert selected_tab == f"page:{pages[0]['id']}"
    assert pages[0]['layout']['graph-layout'] == 'one'
    assert pages[0]['layout']['graph-rows'] == 1
    assert pages[0]['layout']['graph-columns'] == 1


def test_confirming_a_tab_removal_deletes_that_page(monkeypatch):
    _ctx(monkeypatch, 'tab-remove-confirm.n_clicks')
    pages = [
        {'id': 'p1', 'name': 'First', 'charts': [], 'filters': []},
        {'id': 'p2', 'name': 'Second', 'charts': [], 'filters': []},
    ]
    result = TMonWidget.update_page_state(
        None, None, None, None, None, None,
        {'display': 'block'}, None, None, 1, None,
        'page:p1', None, None,
        None, None, None, None, None, None, None,
        pages, [], [], None,
        pending_remove='p1')
    assert [page['id'] for page in result[0]] == ['p2']


def test_new_chart_is_inserted_at_clicked_layout_slot_and_saved(
        monkeypatch, tmp_path):
    from TMonWidgets.PageConfig import load_dashboard

    monkeypatch.setenv('TMON_DASHBOARD_ROOT', str(tmp_path))
    _ctx(monkeypatch, 'item-add.n_clicks')
    pages = [{'id': 'p1', 'name': 'Page', 'charts': [
        _spec(title='First'), _spec(title='Second')], 'filters': []}]
    result = TMonWidget.update_page_state(
        None, None, None, 1, None, None, {'display': 'block'}, None,
        None, None, 0, 'page:p1', 'page:p1|1', None, None,
        'bar', None, 'actor.name', None, None, None,
        pages, [], [], None,
        item_title='Inserted', item_y=COUNT_LABEL, item_aggregation='count',
        app_path='/simlet/17/session/23/dashboard/default')

    charts = result[0][0]['charts']
    assert [chart.get('title') for chart in charts] == [
        'First', 'Inserted', 'Second']
    saved = load_dashboard('default', '17', '23')
    assert [chart.get('title') for chart in saved['tabs'][0]['charts']] == [
        'First', 'Inserted', 'Second']


def test_editing_a_graph_replaces_the_spec_with_its_labels(monkeypatch):
    _ctx(monkeypatch, 'item-add.n_clicks')
    original = _spec()
    _, charts, _, _, _ = TMonWidget.update_page_state(
        None, None, None, 1, None, None,
        {'display': 'block'}, None, None, None, None,
        'page:p1', None, None, None,
        'bar', None, 'actor.name', None, None, None,
        [], [original], [], None,
        item_edit_index={'index': 'chart:0'},
        item_title='Edited title', item_xlabel='Player', item_ylabel='Count',
        item_y=COUNT_LABEL, item_aggregation='count')
    assert len(charts) == 1
    assert charts[0]['title'] == 'Edited title'
    assert charts[0]['x_label'] == 'Player'
    assert charts[0]['y_label'] == 'Count'


# --- translations ----------------------------------------------------------


def test_edit_mode_labels_exist_in_every_language():
    keys = [
        'edit.mode.enable', 'edit.mode.disable', 'edit.remove', 'edit.item',
        'edit.graph', 'edit.filter', 'edit.new_tab', 'edit.remove_tab',
        'edit.confirm_tab', 'edit.label.title', 'edit.label.x', 'edit.label.y',
        'edit.mode.manage', 'edit.page', 'edit.layout', 'edit.config',
        'page.new', 'page.edit', 'page.icon', 'page.icon.document',
        'page.icon.chart', 'page.icon.bar_chart', 'page.icon.pie_chart',
        'page.icon.table', 'page.icon.chart_circle', 'page.icon.dashboard',
        'page.icon.board', 'page.icon.layers', 'visual.y',
    ]
    for language in ('en', 'es', 'fr'):
        for key in keys:
            assert I18n.translate(key, language) != key
