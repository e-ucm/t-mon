import base64
import logging
import re
import dash
from dash import html, dash_table, dcc, callback, Output, Input, State, no_update
from dash.exceptions import PreventUpdate
import pandas as pd
import json
import TMonWidgets
from TMonWidgets.BrandAssets import (
    LOGO_SRC, WORDMARK_SRC, USER_ICON_SRC, POWER_ICON_SRC, INFO_ICON_SRC,
    CONTACT_ICON_SRC,
)
from TMonWidgets import I18n
from TMonWidgets import DefaultDashboard, GraphTypes
from LoadProcessStatements import resolve_actor_name_column, flatten_for_display
from TMonWidgets.ActivityFilter import filter_df_by_activities, statements_activity_ids
from TMonWidgets.ChartBuilder import (
    AGGREGATION_LABELS,
    CHART_TYPES,
    COUNT_LABEL,
    CREATED_CHARTS_PARAM,
    MAX_CREATED_CHARTS,
    build_chart,
    chartable_columns,
    decode_specs,
    describe,
    encode_spec,
    normalise_spec,
    numeric_columns,
)
from TMonWidgets.MultiSelector import (
    MAX_PAGE_FILTERS,
    MAX_TOTAL_FILTERS,
    PAGE_FILTER_PARAM,
    apply_page_filters,
    decode_filters,
    encode_filters,
    filter_options,
    filterable_columns,
    normalise_filter,
)
from TMonWidgets.PageConfig import (
    LAYOUT_KEYS,
    dashboard_context,
    list_dashboard_history,
    load_dashboard,
    revert_dashboard,
    save_dashboard,
    build_document,
    import_config,
    list_saved,
    load_named,
    save_named,
    delete_named,
    serialize as serialize_config,
)
from TMonWidgets.UserRoles import is_admin
from urllib.parse import unquote, urlencode
from datetime import datetime
import uuid

# Query parameter carrying the activities left out of the view. The name is deliberately
# not `activity`: get_value_from_url matches substrings, so `activity=` would also be
# found inside `hidden-activity=` and would read back the wrong value.
HIDDEN_ACTIVITIES_PARAM = "hidden-activity"

# A user-defined visualisation page is a tab whose value starts with this prefix;
PAGE_TAB_PREFIX = "page:"

# Edit mode reveals the controls that change a dashboard: removing a tab or a
# visualisation, adding a tab, and editing a graph with its labels. In view mode the
# same nodes stay in the layout with display:none, so Dash ids exist on first render.
NEW_TAB_ADD_ID = "new-tab-add"


def edit_control_style(edit_mode):
    """Visibility shared by the first render and every later callback."""
    return {'display': 'block'} if edit_mode else {'display': 'none'}


def edit_button_style(edit_mode, margin='0'):
    """Small inline button style for a control that only exists in edit mode."""
    return {
        'display': 'inline-block' if edit_mode else 'none',
        'background': 'none', 'border': 'none', 'cursor': 'pointer',
        'color': BRAND_PRIMARY, 'fontSize': '14px', 'margin': margin,
    }

# A button row only earns its place when there is a choice to make, which needs at least
# two activities: a selection that is a single activity, and a data set that names none,
# are both views the user cannot narrow.
MIN_ACTIVITIES_TO_CHOOSE = 2

def get_value_from_url(url, valueId, urlValuesDelimiter='&'):
    """Read a parameter from a query string or a URL containing one."""
    from urllib.parse import parse_qs, urlsplit

    raw = str(url or '')
    parsed = urlsplit(raw)
    query = parsed.query or (raw if not parsed.scheme and '?' not in raw else '')
    # Older clients may have concatenated query strings with '?' instead of '&'.
    query = query.replace('?', '&')
    key = valueId.rstrip('=')
    values = parse_qs(query, keep_blank_values=True).get(key)
    return values[-1] if values else None

def render_homepage_content():
    """The default view before a dashboard tab has been chosen."""
    return [
        html.H2('T-Mon Home Page.'),
        html.H3(I18n.t('dashboard.no_tab_selected')),
    ]


# Tabs of the default dashboard carry the same icons as their legacy ids. A new
# id from a deployment file gets a plain one; the icon is chrome, not wording.
DEFAULT_TAB_ICON_PATH = 'M12 5v14M5 12h14'


def dashboard_tabs():
    """The tab bar of the deployed dashboard, or the compatibility tabs.

    Returns an empty list: T-Mon no longer ships default dashboard tabs
    (Progress, Videos, etc.). Users create their own tabs and pages. Home and
    the raw xAPI data viewer are the only built-in system tabs.
    """
    return []


def default_tab_page(tab):
    """The definition's tab and page for a tab value, if it has one."""
    if not DASHBOARD_DEFINITION:
        return None, None
    return DefaultDashboard.find_tab(tab, DASHBOARD_DEFINITION)


def definition_filters(tab, page, selected):
    """The general and page filters of a default tab, with the live selections."""
    if not tab:
        return []
    specs = DefaultDashboard.filters_for(
        tab['id'], page['id'] if page else None, DASHBOARD_DEFINITION)
    return DefaultDashboard.with_selected_values(specs, selected)


def render_definition_filter_controls(filters, df):
    """Filter row above a default page. Its labels come from the definition."""
    controls = []
    for spec in filters or []:
        values = list(spec.get('values') or [])
        controls.append(html.Div([
            html.Span(f"{spec['label']}: ", style={'marginRight': '6px'}),
            dcc.Dropdown(
                id={'type': 'definition-filter', 'index': spec['id']},
                options=filter_options(df, spec['column']),
                value=(values if spec['mode'] == 'multi'
                       else (values[0] if values else None)),
                multi=spec['mode'] == 'multi',
                clearable=True,
                style={'width': '260px', 'display': 'inline-block',
                       'marginRight': '12px'},
            ),
        ], style={'display': 'inline-block', 'marginBottom': '8px'}))
    return html.Div(controls, style={
        'display': 'flex', 'flexWrap': 'wrap', 'alignItems': 'center',
        'gap': '8px', 'marginBottom': '10px',
    }) if controls else html.Div()


def render_default_page(tab, page, df, chart_df, selected, edit_mode=False,
                        admin=False, overrides=None, show_filters=True):
    """Draw a tab of the default definition from its own data and wording.

    An administrator in edit mode gets an Edit control on every graph the chart
    builder can redraw. A saved override replaces the figure but never the
    deployed JSON, so other users keep seeing the definition as written.
    """
    children = [html.H3(tab['title'])]
    if tab.get('markdown'):
        children.append(dcc.Markdown(tab['markdown'], dangerously_allow_html=False))
    if page.get('markdown'):
        children.append(dcc.Markdown(page['markdown'], dangerously_allow_html=False))
    if show_filters:
        children.append(render_definition_filter_controls(
            definition_filters(tab, page, selected), df))
    for graph in page.get('graphs') or []:
        key = default_graph_key(tab['id'], page['id'], graph['id'])
        override = (overrides or {}).get(key)
        figure = (build_chart(chart_df, override) if override
                  else GraphTypes.render_graph(chart_df, graph))
        node = dcc.Graph(
            id=f"default-{tab['id']}-{page['id']}-{graph['id']}",
            figure=figure,
        )
        if edit_mode and admin and default_graph_spec(graph) is not None:
            label = describe(override) if override else (
                graph.get('title') or str(graph.get('id')))
            node = html.Div([
                html.Div([
                    html.Span(label, style={'fontFamily': INTER_FONT,
                                            'fontSize': 13,
                                            'marginRight': '10px'}),
                    html.Button(I18n.t('edit.item'),
                                id={'type': 'default-graph-edit', 'index': key},
                                n_clicks=0, title=I18n.t('edit.graph'),
                                style=edit_button_style(True, margin='0 0 5px 0')),
                ]),
                node,
            ])
        children.append(node)
    return html.Div(children)


def render_xapi_data_tab(data_tab, df):
    """The reserved audit tab: the full flattened view, without dashboard filters."""
    table_df = flatten_for_display(df)
    data = table_df.where(pd.notna(table_df), None).to_dict('records')
    children = []
    if data_tab.get('markdown'):
        children.append(dcc.Markdown(data_tab['markdown'],
                                     dangerously_allow_html=False))
    children.extend([
        html.H3(f"Length table : {len(data)}"),
        dash_table.DataTable(
            id='table-all-xapi-data',
            columns=[{"name": column, "id": column} for column in table_df.columns],
            data=data,
            filter_action='native',
            sort_action="native",
            sort_mode="multi",
        ),
    ])
    return html.Div(children)


def url_output(panel_style, query_string, current_pathname=None):
    """Return a clean query string for the dashboard Location's ``search`` prop.

    Keep the pathname and search separate. Writing ``?query`` into a Location's
    pathname makes subsequent updates append another query marker each time.
    """
    if panel_style == {'display': 'block'}:
        return '?' + str(query_string or '').lstrip('?')
    return no_update


def simlet_field(simlet, *keys):
    """
    Read the first of ``keys`` a simlet object carries.

    The dashboard is fed both the raw SimVA objects (``simlet_id``/``simlet_name``
    and, on legacy servers, ``_id``/``_name``) and the normalised ones used by the
    browser grid (``id``/``name``). Metadata may also be nested under ``metadata``
    or ``info``. Looking in all of those places keeps one renderer for every
    source and tolerates the API adding a prefix later.

    Args:
        simlet (dict): A simlet object from the SimVA API.
        *keys: Field names to try, in order of preference.

    Returns:
        The first non-None value found, or None.
    """
    if not isinstance(simlet, dict):
        return None
    for source in (simlet, simlet.get("metadata"), simlet.get("info")):
        if not isinstance(source, dict):
            continue
        for key in keys:
            if source.get(key) is not None:
                return source[key]
    return None


def simlet_date(value):
    """
    Render a simlet timestamp as ``YYYY/MM/DD``.

    The SimVA API has shipped ISO strings, epoch numbers and nested date objects
    for these fields; all three are accepted, and anything unparseable becomes a
    dash rather than a traceback.

    Args:
        value: A timestamp in any of the supported representations.

    Returns:
        str: The date in ``YYYY/MM/DD`` form, or ``-`` when it is unknown.
    """
    if value in (None, ""):
        return "-"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        stamp = float(value)
        if abs(stamp) > 1e11:  # milliseconds, not seconds
            stamp /= 1000
        try:
            return datetime.fromtimestamp(stamp).strftime("%Y/%m/%d")
        except (ValueError, OSError, OverflowError):
            return "-"
    if isinstance(value, dict):
        return simlet_date(simlet_field(value, "date", "value", "timestamp"))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return "-"
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y/%m/%d")
        except ValueError:
            pass
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(text[:19], pattern).strftime("%Y/%m/%d")
            except ValueError:
                continue
    return "-"


def simlet_count(value):
    """
    Turn a count-like simlet field into an integer.

    The API may send a number, a count string, or the collection itself, so the
    length of a list/dict is used as the count in those cases.

    Args:
        value: The raw field value.

    Returns:
        int: The number of items, or 0 when there is nothing to count.
    """
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, (list, tuple, set, dict, str)):
        return len(value)
    return 0


def tag_text_color(color):
    """
    Choose readable text for a tag chip of the given background colour.

    The API supplies the tag's own ``tag_color``, which can be light enough
    that white text disappears. A simple brightness check keeps the label
    legible on both dark and light chips.

    Args:
        color: The tag's CSS colour.

    Returns:
        str: A light or dark text colour.
    """
    if not isinstance(color, str):
        return TEXT_PRIMARY
    value = color.strip().lstrip('#')
    if len(value) == 3:
        value = ''.join(character * 2 for character in value)
    if len(value) not in (6, 8) or any(character not in '0123456789abcdefABCDEF'
                                      for character in value):
        return TEXT_PRIMARY
    red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    brightness = (0.299 * red + 0.587 * green + 0.114 * blue) / 255
    return DARK_BACKGROUND if brightness > 0.65 else TEXT_PRIMARY


def simlet_tags(simlet):
    """
    Read the tags of a simlet, keeping the colour each one was given in SimVA.

    A tag from the API looks like
    ``{"tag_id": 1, "tag_name": "test", "tag_color": "#3b82f6"}``. Plain
    strings and name-to-colour maps are accepted as well, so a tag still shows
    up when the API leaves out its colour.

    Args:
        simlet (dict): A simlet object from the SimVA API.

    Returns:
        list: ``{"name": ..., "color": ...}`` pairs, empty when there are none.
    """
    value = simlet_field(simlet, "tags", "tag", "simlet_tags")
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [{"name": part.strip(), "color": BRAND_PRIMARY}
                for part in value.split(",") if part.strip()]
    if isinstance(value, dict):
        return [{"name": str(name).strip(),
                 "color": str(color).strip() if color else BRAND_PRIMARY}
                for name, color in value.items() if str(name).strip()]
    if isinstance(value, (list, tuple, set)):
        tags = []
        for tag in value:
            if isinstance(tag, dict):
                name = simlet_field(tag, "tag_name", "name", "tag", "label", "value")
                color = simlet_field(tag, "tag_color", "color", "colour")
            else:
                name, color = tag, None
            if name is None or not str(name).strip():
                continue
            tags.append({
                "name": str(name).strip(),
                "color": str(color).strip() if color else BRAND_PRIMARY,
            })
        return tags
    return [{"name": str(value), "color": BRAND_PRIMARY}]


def simlet_participants(simlet):
    """
    Count the participants of a simlet.

    Some API versions publish a top-level participant count; others only list
    the groups. In the latter case the participants named by each group are
    added up. With neither, the count is zero.

    Args:
        simlet (dict): A simlet object from the SimVA API.

    Returns:
        int: The number of participants.
    """
    # SimvaBrowser calls /simlets/<id>/groups/participants/count while loading
    # the studies and annotates each one with `participants_count`.
    explicit = simlet_field(
        simlet, "participants_count", "participants", "participant_count",
        "nb_participants", "users")
    if explicit is not None:
        return simlet_count(explicit)
    groups = simlet_field(simlet, "groups", "group_count", "nb_groups")
    if isinstance(groups, (list, tuple, set)):
        return sum(
            simlet_count(simlet_field(group, "participants", "users", "members",
                                      "participant_ids"))
            for group in groups if isinstance(group, dict)
        )
    return 0


def simlet_tile_details(simlet):
    """
    Collect the metadata a simlet tile shows, whatever the API called its fields.

    Args:
        simlet (dict): A simlet object, raw or normalised.

    Returns:
        dict: The values to put on the tile.
    """
    return {
        "created": simlet_date(simlet_field(
            simlet, "created_at", "created", "creation_date", "creationDate", "createdAt")),
        "updated": simlet_date(simlet_field(
            simlet, "updated_at", "updated", "last_updated", "modified_at", "updatedAt")),
        "sessions": simlet_count(simlet_field(
            simlet, "sessions", "session_count", "nb_sessions", "total_sessions")),
        "groups": simlet_count(simlet_field(
            simlet, "groups", "group_count", "nb_groups")),
        "participants": simlet_participants(simlet),
        "tags": simlet_tags(simlet),
    }


def render_simlet_tiles(studies):
    """
    Render a grid of simlet (simlet) tiles using TMON.figcraft design tokens.

    Each tile carries the simlet name together with its creation and update
    dates, the number of sessions, groups and participants, and its tags.

    Args:
        studies (list): List of simlet objects from the SimVA API.

    Returns:
        html.Div: A grid of simlet tiles.
    """
    if not studies:
        return html.Div(I18n.t('simlets.no_studies'))

    tiles = []
    for i, simlet in enumerate(studies):
        simlet_id = (simlet_field(simlet, "id", "simlet_id", "_id")
                     or simlet_field(simlet, "name", "simlet_name", "_name")
                     or f"simlet {i+1}")
        simlet_name = (simlet_field(simlet, "name", "simlet_name", "_name")
                       or str(simlet_id))
        details = simlet_tile_details(simlet)

        # The card is a light surface, so its text has to be dark; the light
        # tokens are only legible on the dark header.
        meta_style = {
            'fontFamily': INTER_FONT,
            'fontSize': 11,
            'lineHeight': '18px',
            'color': TEXT_SECONDARY,
            'whiteSpace': 'nowrap',
            'overflow': 'hidden',
            'textOverflow': 'ellipsis',
        }
        tag_chips = [
            html.Span(
                tag['name'],
                style={
                    'display': 'inline-block',
                    'backgroundColor': tag['color'],
                    'color': tag_text_color(tag['color']),
                    'fontFamily': INTER_FONT,
                    'fontSize': 10,
                    'lineHeight': '16px',
                    'padding': '0 8px',
                    'margin': '2px 4px 0 0',
                    'borderRadius': 10,
                    'whiteSpace': 'nowrap',
                },
            )
            for tag in details['tags']
        ]
        tile = html.A(
            html.Div([
                html.Div(
                    simlet_name[:50] + ("..." if len(simlet_name) > 50 else ""),
                    style={
                        'fontFamily': INTER_FONT,
                        'fontSize': 14,
                        'fontWeight': '500',
                        'color': DARK_BACKGROUND,
                        'padding': '12px 12px 8px',
                        'height': '44px',
                        'boxSizing': 'border-box',
                        'display': 'flex',
                        'alignItems': 'center',
                        'textOverflow': 'ellipsis',
                        'whiteSpace': 'nowrap',
                        'overflow': 'hidden',
                        'borderBottom': '1px solid rgba(0,0,0,0.1)',
                    }
                ),
                html.Div([
                    html.Div(f"{I18n.t('info.created_at')}: {details['created']}",
                             style=meta_style),
                    html.Div(f"{I18n.t('info.updated_at')}: {details['updated']}",
                             style=meta_style),
                    html.Div(f"{I18n.t('sessions.title')}: {details['sessions']}",
                             style=meta_style),
                    html.Div([
                        html.Span(f"{I18n.t('groups.title')}: {details['groups']}",
                                  style={'marginRight': '18px'}),
                        html.Span(f"{I18n.t('participants.title')}: "
                                  f"{details['participants']}"),
                    ], style=meta_style),
                    html.Div(f"{I18n.t('info.tags')}:",
                             style=dict(meta_style, marginTop='4px')),
                    html.Div(
                        tag_chips if tag_chips else html.Span(
                            I18n.t('info.tags.no_tags'), style={'color': TEXT_SECONDARY}),
                        style=dict(meta_style, whiteSpace='normal'),
                    ),
                ], style={'padding': '8px 12px 12px'}),
            ],
                style={
                    'backgroundColor': LIGHT_CARD,
                    'border': '1px solid rgba(0,0,0,0.1)',
                    'borderRadius': 8,
                    'width': f'{SIMLET_TILE_WIDTH}px',
                    'height': f'{SIMLET_TILE_HEIGHT}px',
                    'boxSizing': 'border-box',
                    'margin': f'{SIMLET_TILE_MARGIN}px',
                    'display': 'inline-block',
                    'verticalAlign': 'top',
                    'transition': 'transform 0.2s',
                }
            ),
            href=f"/simlet/{simlet_id}",
            style={
                'textDecoration': 'none',
                'color': 'inherit',
            }
        )
        tiles.append(tile)

        # Add row break after every 4 tiles
        if (i + 1) % 4 == 0 and i < len(studies) - 1:
            tiles.append(html.Div(style={'clear': 'both'}))

    # Fill remaining space if less than 4 in last row
    remaining = len(studies) % 4
    if remaining > 0:
        for _ in range(4 - remaining):
            tiles.append(html.Div(style={
                'width': f'{SIMLET_TILE_WIDTH}px',
                'height': f'{SIMLET_TILE_HEIGHT}px',
                'backgroundColor': 'transparent',
            }))

    return html.Div(tiles, style={'padding': '20px'})

def _dashboard_name(dashboard):
    """Read a display name from a string or a config document."""
    if isinstance(dashboard, str):
        return dashboard
    if isinstance(dashboard, dict):
        for key in ("name", "title", "dashboard", "id"):
            value = dashboard.get(key)
            if value:
                return str(value)
    return str(dashboard)


def render_dashboard_tiles(dashboards, simlet_id=None, session_id=None):
    """
    Render a grid of dashboard tiles using TMON.figcraft design tokens.

    Each tile links to the dashboard named by the entry, so a session can
    expose several dashboards side by side (ADR 0025).

    Args:
        dashboards (list): Dashboard names or configuration documents.
        simlet_id: Optional simlet id used to build the dashboard URL.
        session_id: Optional session id used to build the dashboard URL.

    Returns:
        html.Div: A grid of dashboard tiles.
    """
    if not dashboards:
        return html.Div(I18n.t('dashboard.no_dashboards'),
                        style={'fontFamily': INTER_FONT, 'padding': '20px'})

    tiles = []
    for i, dashboard in enumerate(dashboards):
        name = _dashboard_name(dashboard)
        if simlet_id and session_id:
            href = f"/simlet/{simlet_id}/session/{session_id}/dashboard/{name}"
        elif simlet_id:
            href = f"/simlet/{simlet_id}/dashboard/{name}"
        else:
            href = f"/dashboard/{name}"

        # Remove button on non-default tiles (ADR 0025).
        remove_button = None
        if name != 'default':
            remove_index = (
                f"simlet_id:{simlet_id or ''}|session_id:{session_id or ''}|name:{name}"
                if (simlet_id is not None or session_id is not None)
                else f"name:{name}"
            )
            remove_button = html.Button(
                '×',
                id={'type': 'dashboard-remove', 'index': remove_index},
                n_clicks=0,
                title=I18n.t('dashboard.remove'),
                className='dashboard-remove-btn',
                style={
                    'background': 'rgba(240, 118, 103, 0.1)', 'border': 'none',
                    'color': '#f07667', 'cursor': 'pointer',
                    'fontSize': 20, 'fontWeight': 'bold',
                    'padding': '0',
                    'width': '24px', 'height': '24px',
                    'display': 'flex', 'alignItems': 'center', 'justifyContent': 'center',
                    'position': 'absolute', 'top': '8px', 'right': '8px',
                    'zIndex': 10,
                    'borderRadius': '4px',
                    'lineHeight': '1',
                })

        tile_content = html.Div([
            html.Div(
                name,
                style={
                    'fontFamily': INTER_FONT,
                    'fontSize': 14,
                    'fontWeight': '500',
                    'color': DARK_BACKGROUND,
                    'padding': '12px',
                    'height': '44px',
                    'boxSizing': 'border-box',
                    'display': 'flex',
                    'alignItems': 'center',
                    'whiteSpace': 'nowrap',
                    'overflow': 'hidden',
                    'textOverflow': 'ellipsis',
                    'borderBottom': '1px solid rgba(0,0,0,0.1)',
                }
            ),
            html.Div(
                I18n.t('dashboard.open'),
                style={
                    'fontFamily': INTER_FONT,
                    'fontSize': 12,
                    'color': TEXT_SECONDARY,
                    'padding': '8px 12px',
                }
            ),
        ],
            style={
                'backgroundColor': LIGHT_CARD,
                'border': '1px solid rgba(0,0,0,0.1)',
                'borderRadius': 8,
                'width': f'{SIMLET_TILE_WIDTH}px',
                'height': '120px',
                'boxSizing': 'border-box',
            }
        )

        if remove_button is not None:
            tile = html.Div([
                html.A(
                    tile_content,
                    href=href,
                    style={'textDecoration': 'none', 'color': 'inherit', 'height': '100%', 'display': 'block'},
                ),
                remove_button,
            ],
                style={
                    'display': 'inline-block',
                    'verticalAlign': 'top',
                    'margin': f'{SIMLET_TILE_MARGIN}px',
                    'position': 'relative',
                })
        else:
            tile = html.A(
                tile_content,
                href=href,
                style={'textDecoration': 'none', 'color': 'inherit', 'height': '100%', 'display': 'inline-block',
                       'verticalAlign': 'top', 'margin': f'{SIMLET_TILE_MARGIN}px'},
            )
        tiles.append(tile)

        if (i + 1) % 4 == 0 and i < len(dashboards) - 1:
            tiles.append(html.Div(style={'clear': 'both'}))

    # [+] tile to create a new dashboard (ADR 0025).
    add_index = (
        f"simlet_id:{simlet_id or ''}|session_id:{session_id or ''}"
        if (simlet_id is not None or session_id is not None)
        else 'new'
    )
    tiles.append(html.Button(
        '+',
        id={'type': 'dashboard-add', 'index': add_index},
        n_clicks=0,
        title=I18n.t('dashboard.new'),
        style={
            'width': f'{SIMLET_TILE_WIDTH}px',
            'height': '120px',
            'margin': f'{SIMLET_TILE_MARGIN}px',
            'backgroundColor': LIGHT_CARD,
            'border': f'2px dashed {BRAND_PRIMARY}',
            'borderRadius': 8,
            'fontSize': 32,
            'color': BRAND_PRIMARY,
            'cursor': 'pointer',
            'display': 'inline-block',
            'verticalAlign': 'top',
        }))

    return html.Div(tiles, style={'padding': '20px'})


# Aliases used by different callers.
render_dashboard_cards = render_dashboard_tiles
render_dashboards = render_dashboard_tiles


@callback(
    Output('content', 'style'),
    Input('t-mon-tabs', 'value')
)
def show_interpretation_log_on_arrival(tab):
    """Keep the load/interpretation log only until a tab is chosen."""
    if tab is None or tab == '':
        return {'display': 'block'}
    return {'display': 'none'}


@callback(
    [Output('dashboard-tabs-wrapper', 'className'),
     Output('dashboard-tabs-toggle', 'children')],
    Input('dashboard-tabs-toggle', 'n_clicks')
)
def toggle_dashboard_tabs(n_clicks):
    """Switch the vertical tab bar between icons + names and icons only."""
    if (n_clicks or 0) % 2:
        return 'dashboard-tabs-compact', '▶'
    return 'dashboard-tabs-full', '◀'


@callback(
    Output('dashboard-title', 'children'),
    [Input('output-t-mon', 'style'),
     Input('current-simlet', 'children'),
     Input('current-test', 'children')]
)
def update_dashboard_title(style, simlet_name, session_name):
    """Name the open simlet and session in the dashboard header."""
    if style != {'display': 'block'}:
        return ''
    # Children may be empty Dash components rather than text; only real names
    # belong in the title.
    return ' / '.join(str(part) for part in (simlet_name, session_name)
                      if isinstance(part, str) and part)


@callback(
    [
        Output('t-mon-tabs', 'value', allow_duplicate=True),
        Output('config-command', 'data', allow_duplicate=True),
    ],
    Input('output-t-mon', 'style'),
    Input('config-command', 'data'),
    [State('url-t-mon', 'pathname'), State('url', 'pathname'),
     State('url-t-mon', 'search'), State('url', 'search')],
    prevent_initial_call=True,
)
def update_tab(style, config_command, stateUrl, app_path=None, stateSearch=None,
               app_search=None):
    """Select the tab and restore the dashboard named by the current URL."""
    triggered_prop_id = (dash.callback_context.triggered or [{}])[0].get('prop_id', '')
    if 'config-command' in triggered_prop_id and (config_command or {}).get('config'):
        config = config_command['config']
        return (
            config.get('active_tab') or None,
            no_update,
        )
    if style != {"display": "block"}:
        raise PreventUpdate

    # The outer browser URL carries the SIMVA identity used to locate the
    # per-user dashboard file. The nested dashboard Location may instead be an
    # internal route (for example `/dashboard/tab=home_tab`), so prefer the
    # full outer path whenever it identifies a SIMVA dashboard.
    outer_path = str(app_path or "")
    internal_path = str(stateUrl or "")
    search = str(stateSearch or '')

    def named_dashboard(pathname):
        path_only = str(pathname or "").split("?", 1)[0].split("#", 1)[0]
        match = re.search(r"/dashboard/([^/?#]+)", path_only)
        return unquote(match.group(1)) if match else ""

    # The outer browser route identifies the SIMVA user/context; the nested
    # Location can be the only route that names a dashboard after refresh.
    # Prefer whichever URL has an explicit dashboard name, while retaining the
    # outer path for resolving simlet/session storage.
    dashboard_name = named_dashboard(outer_path) or named_dashboard(internal_path)
    path = (outer_path if named_dashboard(outer_path)
            else internal_path if named_dashboard(internal_path)
            else outer_path or internal_path)
    path_only = path.split("?", 1)[0].split("#", 1)[0]
    dashboard_match = re.search(r"/dashboard/([^/?#]*)", path_only)
    has_dashboard = dashboard_match is not None
    requested_tab = (get_value_from_url(search, "tab=")
                     or get_value_from_url(app_search, "tab=")
                     or get_value_from_url(internal_path, "tab=")
                     or get_value_from_url(outer_path, "tab="))
    config_command_value = no_update
    parsed = None

    if has_dashboard and dashboard_name:
        try:
            # The outer URL identifies the per-user SIMVA storage location;
            # the nested URL may be the only one naming the selected dashboard.
            identity = (dashboard_context(outer_path)
                        or dashboard_context(internal_path))
            if identity:
                simlet_id, session_id, _ = identity
                parsed = load_dashboard(dashboard_name, simlet_id, session_id)
            else:
                parsed = load_named(dashboard_name)
        except (ValueError, OSError):
            parsed = None

    if isinstance(parsed, dict):
        new_tab = requested_tab or parsed.get("active_tab") or "home_tab"
        config_command_value = {
            "action": "replace", "config": parsed,
            # Loading a saved dashboard is not a new edit and must not create
            # a revision of the state that was just loaded.
            "persist": False,
            "nonce": uuid.uuid4().hex,
        }
    else:
        new_tab = requested_tab or "home_tab"

    # A session dashboard with no dashboard name in the URL opens with no tab
    # selected: the page shows the simlet/session names first. An explicit
    # name (`default` or a saved dashboard) opens that dashboard.
    if (app_path and '/session/' in app_path and '/dashboard' in app_path
            and not dashboard_name):
        print(f"Session dashboard: no tab selected ({app_path})")
        return None, no_update
    print(f"Tab: {new_tab} - URL : {path}")
    return new_tab, config_command_value


@callback(
    [Output('dashboard-create-modal', 'style'),
     Output('dashboard-create-context', 'data'),
     Output('dashboard-redirect', 'href'),
     Output('dashboard-create-status', 'children')],
    [Input({'type': 'dashboard-add', 'index': dash.dependencies.ALL}, 'n_clicks'),
     Input('dashboard-create-cancel', 'n_clicks'),
     Input('dashboard-create-submit', 'n_clicks')],
    [State('dashboard-create-name', 'value'),
     State('dashboard-create-context', 'data'),
     State('url-t-mon', 'pathname'),
     State('simlet-view-tabs', 'value')],
    prevent_initial_call=True,
)
def handle_dashboard_create_modal(add_clicks, cancel_n, submit_n, name, context, pathname, tab_type=None):
    triggered = (dash.callback_context.triggered or [{}])[0].get('prop_id', '')
    hidden = {'display': 'none', 'position': 'fixed', 'inset': 0,
              'zIndex': 10000, 'justifyContent': 'center',
              'alignItems': 'center', 'backgroundColor': 'rgba(0,0,0,0.4)'}
    visible = {'display': 'flex', 'position': 'fixed', 'inset': 0,
               'zIndex': 10000, 'justifyContent': 'center',
               'alignItems': 'center', 'backgroundColor': 'rgba(0,0,0,0.4)'}
    if 'dashboard-create-submit' in triggered:
        if submit_n and name:
            # Read simlet_id/session_id from the store (set when "+" was clicked),
            # falling back to the URL pathname.
            simlet_id = (context or {}).get('simlet_id')
            session_id = (context or {}).get('session_id')
            if simlet_id is None and session_id is None and pathname and '/simlet/' in pathname:
                parts = pathname.strip('/').split('/')
                if len(parts) >= 2 and parts[0] == 'simlet':
                    simlet_id = parts[1]
                    if len(parts) >= 4 and parts[2] == 'session':
                        session_id = parts[3]
            # If no session_id from context or pathname, and tab_type is 'sessions',
            # use 'active' as default to save to sessions/active folder
            if session_id is None and tab_type == 'sessions':
                session_id = 'active'
            try:
                if simlet_id is not None and session_id is not None:
                    save_dashboard(str(name).strip(), build_document(),
                                   simlet_id=simlet_id, session_id=session_id)
                else:
                    save_named(str(name).strip(), build_document(),
                               simlet_id=simlet_id, session_id=session_id)
            except (OSError, TypeError, ValueError) as error:
                return (visible, context or {}, dash.no_update,
                        f"{I18n.t('dashboard.save_error')}: {error}")
            if simlet_id and session_id:
                redirect = f"/simlet/{simlet_id}/session/{session_id}/dashboard/{str(name).strip()}"
            elif simlet_id:
                redirect = f"/simlet/{simlet_id}/dashboard/{str(name).strip()}"
            else:
                redirect = f"/dashboard/{str(name).strip()}"
            return hidden, {}, redirect, ''
        return hidden, {}, dash.no_update, ''
    if 'dashboard-create-cancel' in triggered:
        return hidden, {}, dash.no_update, ''
    if any(int(click or 0) > 0 for click in (add_clicks or [])):
        # Store the simlet_id/session_id from the clicked "+" button's index,
        # so the dashboard is saved at the location nearest the closest session.
        simlet_id = None
        session_id = None
        prop_id = (dash.callback_context.triggered or [{}])[0].get('prop_id', '')
        if 'dashboard-add' in prop_id:
            try:
                btn_id = __import__('json').loads(prop_id.rsplit('.n_clicks', 1)[0])
                idx = btn_id.get('index', '')
                if isinstance(idx, str) and '|' in idx:
                    for part in idx.split('|'):
                        if ':' in part:
                            k, v = part.split(':', 1)
                            if v:
                                if k == 'simlet_id':
                                    simlet_id = v
                                elif k == 'session_id':
                                    session_id = v
            except Exception:
                pass
        # Fall back to URL pathname if the button index didn't carry context.
        if (simlet_id is None and session_id is None) and pathname and '/simlet/' in pathname:
            parts = pathname.strip('/').split('/')
            if len(parts) >= 2 and parts[0] == 'simlet':
                simlet_id = parts[1]
                if len(parts) >= 4 and parts[2] == 'session':
                    session_id = parts[3]
        return (visible, {'simlet_id': simlet_id, 'session_id': session_id},
                dash.no_update, '')
    raise PreventUpdate


@callback(
    Output('dashboard-redirect', 'href', allow_duplicate=True),
    Input({'type': 'dashboard-remove', 'index': dash.dependencies.ALL}, 'n_clicks'),
    [State('url-t-mon', 'pathname'),
     State('url', 'pathname')],
    prevent_initial_call=True,
)
def delete_dashboard(remove_n_clicks, pathname, url_pathname):
    """Delete a saved dashboard from its tile and refresh the page."""
    if not any(int(click or 0) > 0 for click in remove_n_clicks):
        raise PreventUpdate

    triggered = (dash.callback_context.triggered or [{}])[0].get('prop_id', '')
    try:
        btn_id = __import__('json').loads(triggered.rsplit('.n_clicks', 1)[0])
        idx = btn_id.get('index', '')
    except Exception:
        raise PreventUpdate

    simlet_id = None
    session_id = None
    dname = None
    if isinstance(idx, str) and '|' in idx:
        for part in idx.split('|'):
            if ':' in part:
                k, v = part.split(':', 1)
                if v:
                    if k == 'simlet_id':
                        simlet_id = v
                    elif k == 'session_id':
                        session_id = v
                    elif k == 'name':
                        dname = v
    elif isinstance(idx, str) and idx.startswith('name:'):
        dname = idx[len('name:'):]

    if not dname:
        raise PreventUpdate

    try:
        delete_named(dname, simlet_id=simlet_id, session_id=session_id)
    except Exception:
        pass

    effective_path = pathname if (pathname and '/simlet/' in pathname) else url_pathname
    if not effective_path:
        effective_path = '/'
    if simlet_id and session_id:
        redirect = f"/simlet/{simlet_id}/session/{session_id}"
    elif simlet_id:
        redirect = f"/simlet/{simlet_id}"
    else:
        redirect = "/dashboard/"
    return redirect



# Make studies available to the dashboard
TMonWidgets.accepted_studies = getattr(TMonWidgets, "accepted_studies", [])
# Sessions of the currently open simlet, published by the SIMVA browser so the
# sessions list can draw them without making its own API calls.
TMonWidgets.accepted_sessions = getattr(TMonWidgets, "accepted_sessions", [])


def activity_name_of(activity_id):
    """
    Return the label of an activity, its SimVA name when the selection named it.

    Args:
        activity_id (str): The id of the activity.

    Returns:
        str: The name published for that id, or the id itself when there is none, which
            is the case for anything that does not come from a SimVA session.
    """
    for activity in getattr(TMonWidgets, "sessionActivities", []) or []:
        if activity.get("id") == str(activity_id):
            return activity.get("name") or str(activity_id)
    return str(activity_id)


def hidden_activities_from_url(pathname):
    """
    Read the activities a link leaves out of the view.

    Args:
        pathname (str): The dashboard URL, query parameters included.

    Returns:
        list: The activity ids named by the URL, empty when it names none.
    """
    found = get_value_from_url(pathname or "", f"{HIDDEN_ACTIVITIES_PARAM}=")
    return [value for value in found.split(",") if value] if found else []


def created_charts_from_url(pathname):
    """
    Read the charts a link asks for.

    Args:
        pathname (str): The dashboard URL, query parameters included.

    Returns:
        list: The chart descriptions named by the URL, empty when it names none.
    """
    return decode_specs(get_value_from_url(pathname or "", f"{CREATED_CHARTS_PARAM}="))


def page_filters_from_url(pathname):
    """Read the page filters a link asks for."""
    return decode_filters(get_value_from_url(pathname or "", f"{PAGE_FILTER_PARAM}="))


def new_page_id():
    """A short id for a user-defined page, unique enough for one session."""
    return uuid.uuid4().hex[:10]


def page_layout_from_controls(layout, rows, columns, vertical_count,
                              horizontal_count, split_columns, split_counts):
    """Build a page's arrangement without carrying dimensions from other modes."""
    if layout not in {value for value, _ in GRAPH_LAYOUT_OPTIONS}:
        layout = 'one'

    def count(value, default):
        try:
            return min(MAX_GRAPHS_PER_PAGE, max(1, int(value or default)))
        except (TypeError, ValueError):
            return default

    rows = count(rows, 3)
    columns = count(columns, 2)
    vertical_count = count(vertical_count, 3)
    horizontal_count = count(horizontal_count, 2)
    split_columns = count(split_columns, 2)
    safe_split_counts = [count(value, 2) for value in (split_counts or [])]
    safe_split_counts = safe_split_counts[:split_columns]
    safe_split_counts.extend([2] * (split_columns - len(safe_split_counts)))

    if layout == 'one':
        return {'graph-layout': layout}
    if layout == 'vertical':
        return {'graph-layout': layout, 'graph-rows': vertical_count,
                'graph-columns': 1}
    if layout == 'horizontal':
        return {'graph-layout': layout, 'graph-columns': horizontal_count}
    if layout == 'grid':
        return {'graph-layout': layout, 'graph-rows': rows,
                'graph-columns': columns}
    return {'graph-layout': layout, 'graph-split-columns': split_columns,
            'graph-split-counts': safe_split_counts}


def page_key(tab):
    """The item-store key for a tab value."""
    if isinstance(tab, str) and tab.startswith(PAGE_TAB_PREFIX):
        return tab
    return None


def page_by_key(pages, key):
    """Find a stored custom page by its tab value or its id."""
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        identifier = str(page.get("id") or "")
        if key in (identifier, f"{PAGE_TAB_PREFIX}{identifier}"):
            return page
    return None


def items_for_key(key, pages, charts, filters):
    """Return the charts and filters held by the active page."""
    def as_list(value):
        return list(value) if isinstance(value, list) else []
    page = page_by_key(pages, key)
    if page is not None:
        return as_list(page.get("charts")), as_list(page.get("filters"))
    return as_list(charts), as_list(filters)


def chart_grid_location(position, layout=None):
    """Map a zero-based chart slot to its one-based grid row and column."""
    layout = layout if isinstance(layout, dict) else {}
    try:
        position = max(0, int(position))
    except (TypeError, ValueError):
        position = 0
    mode = layout.get('graph-layout', 'one')
    if mode == 'horizontal':
        return 1, position + 1
    if mode == 'grid':
        try:
            columns = min(MAX_GRAPHS_PER_PAGE, max(
                1, int(layout.get('graph-columns', 2))))
            rows = min(MAX_GRAPHS_PER_PAGE, max(
                1, int(layout.get('graph-rows', 3))))
        except (TypeError, ValueError):
            columns, rows = 2, 3
        page_size = max(1, rows * columns)
        local_position = position % page_size
        return local_position // columns + 1, local_position % columns + 1
    if mode == 'split':
        try:
            counts = [max(0, int(value)) for value in
                      layout.get('graph-split-counts', [2, 2])]
        except (TypeError, ValueError):
            counts = [2, 2]
        counts = counts or [1]
        local_position = position % max(1, sum(counts))
        offset = 0
        for column, count in enumerate(counts, start=1):
            if local_position < offset + count:
                return local_position - offset + 1, column
            offset += count
    # The one and vertical layouts place one graph per row.
    return position + 1, 1


def reflow_chart_positions(charts, layout=None, reset_grid=False):
    """Persist sequence positions and, when requested, recalculate grid cells."""
    result = []
    for index, chart in enumerate(charts or []):
        if not isinstance(chart, dict):
            continue
        spec = dict(chart, position=index)
        if reset_grid or not spec.get('row') or not spec.get('column'):
            row, column = chart_grid_location(index, layout)
            spec['row'], spec['column'] = row, column
        normalised = normalise_spec(spec)
        if normalised is not None:
            result.append(normalised)
    return result


def swap_chart_positions(charts, source_index, target_index, layout=None):
    """Swap two chart grid locations and retain their new row/column values."""
    charts = [dict(chart) for chart in charts or [] if isinstance(chart, dict)]
    try:
        source_index, target_index = int(source_index), int(target_index)
    except (TypeError, ValueError):
        return reflow_chart_positions(charts)
    if (source_index == target_index or source_index < 0 or target_index < 0
            or source_index >= len(charts) or target_index >= len(charts)):
        return reflow_chart_positions(charts)

    def location(chart, index):
        try:
            row, column = int(chart.get('row')), int(chart.get('column'))
            if row > 0 and column > 0:
                return row, column
        except (TypeError, ValueError):
            pass
        return chart_grid_location(index, layout)

    source_location = location(charts[source_index], source_index)
    target_location = location(charts[target_index], target_index)
    charts[source_index]['row'], charts[source_index]['column'] = target_location
    charts[target_index]['row'], charts[target_index]['column'] = source_location
    return [normalise_spec(dict(chart, position=index))
            for index, chart in enumerate(charts)]


def ordered_charts(charts):
    """Render charts by their saved position, keeping list order as a stable tie-break."""
    indexed = [(index, chart) for index, chart in enumerate(charts or [])
               if isinstance(chart, dict)]

    def order(entry):
        index, chart = entry
        try:
            position = max(0, int(chart.get('position', index)))
        except (TypeError, ValueError):
            position = index
        return position, index

    return [chart for _, chart in sorted(indexed, key=order)]


def filters_for_tab(tab, pages, filters):
    """Collect user filters assigned to a tab, retaining their owning store key."""
    target_id = str(tab or '').removeprefix(PAGE_TAB_PREFIX)
    available = {str(page.get('id')) for page in pages or []
                 if isinstance(page, dict) and page.get('id')}
    if DASHBOARD_DEFINITION:
        available.update(
            str(tab_def.get('id')) for tab_def in DASHBOARD_DEFINITION.get('tabs', [])
            if isinstance(tab_def, dict) and tab_def.get('id')
            and tab_def.get('id') != DefaultDashboard.XAPI_TAB_ID
        )
    owned = []
    for page in pages or []:
        if not isinstance(page, dict):
            continue
        owner = f"{PAGE_TAB_PREFIX}{page.get('id')}"
        for index, spec in enumerate(page.get('filters') or []):
            if not isinstance(spec, dict):
                continue
            targets = spec.get('target_tab')
            if not targets:
                targets = [str(page.get('id'))]
            elif isinstance(targets, str):
                targets = [targets]
            targets = {str(value).removeprefix(PAGE_TAB_PREFIX) for value in targets}
            if target_id in targets and target_id in available:
                owned.append((owner, index, spec))
    # Filters restored from a shared URL may carry an explicit target ID.
    for index, spec in enumerate(filters if isinstance(filters, list) else []):
        if not isinstance(spec, dict):
            continue
        targets = spec.get('target_tab')
        if isinstance(targets, str):
            targets = [targets] if targets else []
        if targets and target_id in {
                str(value).removeprefix(PAGE_TAB_PREFIX) for value in targets}:
            owned.append(('shared', index, spec))
    return owned


def default_graph_key(tab_id, page_id, graph_id):
    """A stable key for one graph defined by the default dashboard."""
    return f"{tab_id}:{page_id}:{graph_id}"


def default_graph_spec(graph):
    """
    Turn a default-dashboard graph definition into a chart spec.

    Only the types the chart builder can draw are editable through the popup, so
    a heatmap or a table comes back as None and keeps its definition untouched.
    """
    if not isinstance(graph, dict) or graph.get("type") not in CHART_TYPES:
        return None
    x = (graph.get("x") or {}).get("data")
    if not x:
        return None
    y = (graph.get("y") or {}).get("data")
    if not y or y == "count":
        y = COUNT_LABEL
    spec = {
        "type": graph["type"],
        "x": x,
        "y": y,
        "aggregation": (graph.get("aggregation")
                        or ("count" if y == COUNT_LABEL else "mean")),
    }
    for key, value in (("title", graph.get("title")),
                       ("x_label", (graph.get("x") or {}).get("label")),
                       ("y_label", (graph.get("y") or {}).get("label"))):
        if value:
            spec[key] = str(value)
    return normalise_spec(spec)


def find_default_graph(key, dashboard=None):
    """Return the graph definition a ``tab:page:graph`` key names."""
    if dashboard is None:
        dashboard = DASHBOARD_DEFINITION
    if dashboard is None:
        try:
            dashboard = DefaultDashboard.load()
        except Exception:  # noqa: BLE001 - a missing definition is not an edit
            return None
    tab_id, _, rest = str(key or "").partition(":")
    page_id, _, graph_id = rest.partition(":")
    for tab in (dashboard or {}).get("tabs") or []:
        if str(tab.get("id")) != tab_id:
            continue
        for page in tab.get("pages") or []:
            if str(page.get("id")) != page_id:
                continue
            for graph in page.get("graphs") or []:
                if str(graph.get("id")) == graph_id:
                    return graph
    return None


def _default_edit_key(edit_index):
    """The graph key an edit is for, or None when it edits a created chart."""
    raw = str((edit_index or {}).get("index") or "")
    return raw[len("default:"):] if raw.startswith("default:") else None


def render_filter_controls(filters, target, df, edit_mode=True,
                           include_add_slot=True, filter_entries=None):
    """The row of page filters above a page's visualisations."""
    controls = []
    entries = filter_entries or [(target, index, spec)
                                 for index, spec in enumerate(filters or [])]
    target_id = str(target or '').removeprefix(PAGE_TAB_PREFIX)
    for owner, index, spec in entries:
        normalised = normalise_filter(spec, df)
        if normalised is None:
            continue
        assigned = normalised.get('target_tab')
        if assigned:
            assigned_tabs = ([assigned] if isinstance(assigned, str) else assigned)
            assigned_ids = {str(value).removeprefix(PAGE_TAB_PREFIX)
                            for value in assigned_tabs}
            if target_id not in assigned_ids:
                continue
        label = normalised.get('name') or normalised['column']
        row = [html.Span(f"{label}: ", style={'marginRight': '6px'})]
        if not normalised.get('hidden'):
            row.append(dcc.Dropdown(
                id={'type': 'page-filter', 'index': f"{owner}:{index}"},
                options=filter_options(df, normalised["column"]),
                value=normalised["values"] if normalised["mode"] == "multi"
                else (normalised["values"][0] if normalised["values"] else None),
                multi=normalised["mode"] == "multi", clearable=True,
                style={'width': '260px', 'display': 'inline-block',
                       'marginRight': '12px'},
            ))
        row.extend([
            html.Button('×', id={'type': 'item-remove',
                                 'index': f'{owner}:filter:{index}'},
                        n_clicks=0, title=I18n.t('edit.remove'),
                        style={'background': 'none', 'border': 'none',
                               'cursor': 'pointer', 'fontSize': '16px',
                               'display': 'inline-block' if edit_mode else 'none'}),
            html.Button(I18n.t('edit.item'), id={'type': 'item-edit',
                                                'index': f'filter:{owner}:{index}'},
                        n_clicks=0, title=I18n.t('edit.filter'),
                        style=edit_button_style(edit_mode)),
        ])
        controls.append(html.Div(row, style={'display': 'inline-block',
                                             'marginBottom': '8px'}))
    if edit_mode and include_add_slot:
        controls.append(html.Button('+', id={'type': 'item-add-slot',
                                              'index': target},
                                    n_clicks=0, title=I18n.t('visual.open'),
                                    style={'width': '32px', 'height': '32px',
                                           'fontSize': '18px',
                                           'border': f'2px dashed {BRAND_PRIMARY}',
                                           'background': LIGHT_CARD,
                                           'color': BRAND_PRIMARY,
                                           'cursor': 'pointer',
                                           'borderRadius': '6px',
                                           'display': 'block'}))
    return html.Div(controls, style={
        'display': 'flex', 'flexWrap': 'wrap', 'alignItems': 'center',
        'gap': '8px', 'marginBottom': '10px',
    }) if controls else html.Div()

def render_item(spec, index, target, df, is_filter=False, edit_mode=True):
    """One created chart or filter, with its remove and edit buttons."""
    label = 'Filter' if is_filter else describe(spec)
    kind = 'filter' if is_filter else 'chart'
    drag_enabled = not is_filter and bool(edit_mode) and isinstance(target, str)
    return html.Div([
        html.Div([
            html.Span(label, style={'fontFamily': INTER_FONT, 'fontSize': 13,
                                    'marginRight': '10px'}),
            html.Button(I18n.t('edit.remove'), id={'type': 'item-remove',
                                                   'index': f'{kind}:{index}'},
                        n_clicks=0, title=I18n.t('edit.remove'),
                        style={'backgroundColor': 'lightgray', 'marginBottom': '5px',
                               'display': 'inline-block' if edit_mode else 'none'}),
            html.Button(I18n.t('edit.item'), id={'type': 'item-edit',
                                                 'index': f'{kind}:{index}'},
                        n_clicks=0, title=I18n.t('edit.graph' if kind == 'chart'
                                                else 'edit.filter'),
                        style=edit_button_style(edit_mode, margin='0 0 5px 4px')),
        ]),
        dcc.Graph(figure=build_chart(df, spec)),
    ], id={'type': 'chart-position', 'index': f'{target}:{index}'},
       draggable='true' if drag_enabled else 'false',
       **{'data-chart-index': str(index),
          'data-chart-target': str(target or '')})


def render_add_slot(target, edit_mode=True):
    """The single empty slot that opens the creation popup."""
    return html.Button('+', id={'type': 'item-add-slot', 'index': target},
                       n_clicks=0, title=I18n.t('visual.open'),
                       style={'width': '72px', 'height': '72px', 'fontSize': '28px',
                              'border': f'2px dashed {BRAND_PRIMARY}',
                              'background': LIGHT_CARD, 'color': BRAND_PRIMARY,
                              'cursor': 'pointer', 'borderRadius': '8px',
                              'margin': '10px',
                              'display': 'block' if edit_mode else 'none'})


def render_page_items(df, charts, filters, target, edit_mode=True,
                      show_filters=True, layout=None, page_id=None):
    """A page's contents: charts, then one + slot.

    Filters are rendered in the dashboard's top bar (render_top_filter_bar),
    not here.
    """
    items = []
    ordered = ordered_charts(charts)
    for index, spec in enumerate(ordered):
        item = render_item(spec, index, target, df, edit_mode=edit_mode)
        row, column = chart_grid_location(index, layout or {})
        if isinstance(spec, dict):
            try:
                row = max(1, int(spec.get('row', row)))
                column = max(1, int(spec.get('column', column)))
            except (TypeError, ValueError):
                pass
        # The title and count label occupy the first two rows of the outer grid.
        grid_row = row + 2
        item.style = {**(getattr(item, 'style', None) or {}),
                      'gridRow': str(grid_row), 'gridColumn': str(column),
                      'gridArea': f'{grid_row} / {column}'}
        if isinstance(item.id, dict):
            item.id = {'type': 'chart-position',
                       'index': f'{target}:{index}'}
        items.append(item)
    items.append(render_add_slot(target, edit_mode))
    return items


def dashboard_tab_children(pages, edit_mode=False):
    """HomePage, the user-defined tabs, then the new-tab +.

    The + is the last tab entry, after the built-in and all user pages. It
    stays in the DOM in view mode
    so its callback output always has a component to write to; the tab and its
    button are hidden until edit mode is on.
    """
    tabs = []
    # HomePage is the only built-in system tab; every other tab is a page the
    # user made (saved dashboard), so dashboards no longer open on an empty
    # "Create" canvas.
    tabs.append(dcc.Tab(id='dashboard-tab-home_tab', value='home_tab',
                        label=dashboard_tab_label('HomePage',
                            'M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z')))
    # The xAPI data table is always available in edit mode so administrators can
    # inspect raw statements.
    if edit_mode:
        tabs.append(dcc.Tab(id='dashboard-tab-xapi_data',
                            value=DefaultDashboard.XAPI_TAB_ID,
                            label=dashboard_tab_label(
                                'xAPI Data',
                                'M4 4h16v16H4zM4 10h16M10 4v16')))
    for page in pages or []:
        if not isinstance(page, dict) or not page.get("id"):
            continue
        identifier = str(page["id"])
        label = dashboard_tab_label(
            str(page.get("name") or I18n.t('page.unnamed')),
            page.get("icon", DEFAULT_TAB_ICON_PATH))
        if edit_mode:
            label.children = list(label.children) + [
                html.Button('×', id={'type': 'tab-remove', 'index': identifier},
                            n_clicks=0, title=I18n.t('edit.remove_tab'),
                            style=edit_button_style(True, margin='0 0 0 6px')),
            ]
        tabs.append(dcc.Tab(
            id={'type': 'custom-dashboard-tab', 'index': identifier},
            value=f"{PAGE_TAB_PREFIX}{identifier}",
            label=label,
        ))
    # The + is always the last tab, after the built-ins and every user page,
    # including pages added after the dashboard was first rendered.
    tabs.append(dcc.Tab(
        id='new-tab-add-tab',
        disabled=True,
        value='__new_tab__',
        style=edit_control_style(edit_mode),
        label=html.Button('+', id=NEW_TAB_ADD_ID, n_clicks=0,
                          title=I18n.t('edit.new_tab'),
                          style={'display': 'block' if edit_mode else 'none',
                                 'width': '100%',
                                 'border': f'1px dashed {BRAND_PRIMARY}',
                                 'background': LIGHT_CARD, 'color': BRAND_PRIMARY,
                                 'fontSize': '18px', 'cursor': 'pointer'}),
    ))
    return tabs


def current_config(charts, filters, pages, layout, header, hidden, tab,
                   default_overrides=None):
    """The document exported or saved from the dashboard's current state."""
    return build_document(
        charts=charts, filters=filters, pages=pages, layout=layout,
        header=header, hidden=hidden, active_tab=tab,
        default_graph_overrides=default_overrides,
    )


@callback(
    # Declared without a list on purpose. A callback whose outputs are wrapped in a list
    # is a multi-output one even when there is a single output, and Dash then unpacks
    # the returned value as one element per output: a bare list would be spread over the
    # outputs instead of being the value of the only one there is. Written this way the
    # value is the value, list or not, which is what this callback answers with.
    Output('activity-filter-hidden', 'data'),
    [
        Input({'type': 'activity-button', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input('activity-filter-all', 'n_clicks'),
        Input('activity-filter-none', 'n_clicks'),
        # Bumped by the poller when statements arrive, so an activity that produces its
        # first ones joins the row instead of being filtered out of a view it is not in.
        Input("lrs-data-version", "data"),
        # The panel is revealed by a successful analysis, which is when the selection,
        # and with it the statements, changes.
        Input('output-t-mon', 'style'),
        Input('config-command', 'data'),
    ],
    [
        State('activity-filter-hidden', 'data'),
        # The URL is read as a State, never as an Input: the dashboard writes its state
        # into the URL, so an Input here would close a loop back into this callback.
        State('url-t-mon', 'pathname'),
    ]
)
def update_activity_filter(button_n_clicks, all_n_clicks, none_n_clicks, lrs_data_version,
                           panel_style, config_command, hidden, pathname):
    """
    Change which activities are out of the view, and drop what no longer applies.

    The store holds the activities that are *out* of the view rather than the ones in it,
    which is what makes a stale value harmless: the ids of another session are simply not
    in the data, so they hide nothing, and an activity that appears later is on until it
    is clicked.

    Drawing the buttons is left to render_activity_filter, so that this is the only
    callback that writes the store. Were it to draw the row as well, the store would have
    a second writer and the two could disagree about which activities are out.

    A new selection takes its state from the link, which is how a shared link or a reload
    shows what it says, and drops the ids of activities the new selection does not have.
    """
    triggered = dash.callback_context.triggered
    triggered_prop_id = triggered[0]['prop_id'] if triggered else ''
    known = statements_activity_ids(TMonWidgets.xapiData)
    hidden = [str(value) for value in (hidden or [])]
    print(f"Activities : known={known} - hidden={hidden} - triggered={triggered_prop_id}")
    if 'config-command' in triggered_prop_id and (config_command or {}).get('config'):
        hidden = [str(value) for value in
                  (config_command['config'].get('hidden_activities') or [])]
    elif 'output-t-mon' in triggered_prop_id and panel_style == {"display": "block"}:
        hidden = [activity_id for activity_id in hidden_activities_from_url(pathname)
                  if activity_id in known]
    elif 'activity-filter-all' in triggered_prop_id and int(all_n_clicks or 0) > 0:
        hidden = []
    elif 'activity-filter-none' in triggered_prop_id and int(none_n_clicks or 0) > 0:
        hidden = list(known)
    elif 'activity-button' in triggered_prop_id and button_n_clicks and max(button_n_clicks) > 0:
        activity_id = str(json.loads(triggered_prop_id.rsplit('.n_clicks', 1)[0])['index'])
        # Toggling works on the activities that are in the view, since that is what the
        # user sees: the button they pressed leaves the view, and the hidden ones are
        # whatever is left out of it. Written back in the order of the statements, which
        # is the order the buttons are drawn in, so the store and the row never disagree.
        visible = [known_id for known_id in known if known_id not in hidden]
        if activity_id in visible:
            # The activity leaves the view, and the ones that stayed keep their place.
            visible = [known_id for known_id in visible if known_id != activity_id]
        else:
            # The activity comes back, listed where the statements put it.
            visible = [known_id for known_id in known
                       if known_id == activity_id or known_id in visible]
        hidden = [known_id for known_id in known if known_id not in visible]
    if len(known) < MIN_ACTIVITIES_TO_CHOOSE:
        # Nothing to choose between: a single activity, a selection that is an activity
        # itself, or a data set that names none. No row, and no state either, so such a
        # selection is never held to a filter that does not apply to it.
        return []
    # An id that names no activity of the data left behind is dropped: those are what a
    # link to another session carries, they hide nothing, and keeping them would only put
    # ids of another simlet in the next link written out.
    return [known_id for known_id in known if known_id in hidden]


@callback(
    [
        Output('activity-filter-div', 'children'),
        Output('activity-filter-controls', 'style'),
        Output('activity-filter-info', 'children'),
    ],
    [
        Input('activity-filter-hidden', 'data'),
        # New statements may name an activity that was not there to draw a button for.
        Input("lrs-data-version", "data"),
        Input('t-mon-tabs', 'value'),
    ]
)
def render_activity_filter(hidden, lrs_data_version, tab=None):
    """
    Draw the activity buttons only on the xAPI data tab.

    The buttons are built from the data rather than from a list kept alongside it, so
    the row always offers exactly the activities there is something to choose between,
    and one whose first statement has just arrived is there to be chosen.
    """
    if tab != DefaultDashboard.XAPI_TAB_ID or not TMonWidgets.xapiData:
        return [], {'display': 'none'}, ''
    known = statements_activity_ids(TMonWidgets.xapiData)
    if len(known) < MIN_ACTIVITIES_TO_CHOOSE:
        return [], {'display': 'none'}, ''
    hidden = [str(value) for value in (hidden or [])]
    shown = [known_id for known_id in known if known_id not in hidden]
    buttons = [
        html.Button(
            f"{activity_name_of(known_id)} ({known_id})",
            id={'type': 'activity-button', 'index': known_id},
            n_clicks=0,
            # The same green the file buttons use, so "in the view" looks the same
            # everywhere in the browser panel.
            style={'backgroundColor': 'lightgray' if known_id in hidden else 'green'},
        )
        for known_id in known
    ]
    return (
        buttons,
        {'display': 'block'},
        f"{len(shown)} of {len(known)} activities shown",
    )


@callback(
    Output('dashboard-filter-bar', 'children'),
    [
        Input('t-mon-tabs', 'value'),
        Input('dashboard-pages', 'data'),
        Input('page-filters', 'data'),
        Input('definition-filters', 'data'),
        Input('activity-filter-hidden', 'data'),
        Input('lrs-data-version', 'data'),
        Input('edit-mode', 'data'),
        Input('output-t-mon', 'style'),
    ],
)
def render_top_filter_bar(tab, pages, filters, selected, hidden, lrs_version,
                          edit_mode, panel_style):
    """All filters of the open page, in the dashboard's top bar.

    Definition filters apply to all tabs of the dashboard or to one tab only;
    user filters belong to the open page. They share one row so a reader can
    see exactly what narrows the charts, with a filter + at the end in edit
    mode while the page has fewer than MAX_TOTAL_FILTERS filters.

    The player and activity general filters are shown ONLY in the xAPI data tab,
    and hidden on all other tabs.
    """
    if not TMonWidgets.xapiData or not tab:
        return html.Div()
    df = pd.json_normalize(TMonWidgets.xapiData)
    df = resolve_actor_name_column(df)
    df, _ = filter_df_by_activities(df, hidden or [])
    tab_def, page_def = default_tab_page(tab)
    definition_specs = definition_filters(tab_def, page_def, selected or {})
    key = page_key(tab)
    filter_entries = filters_for_tab(tab, pages, filters)
    user_filters = [spec for _, _, spec in filter_entries]
    # Show player and activity general filters ONLY in the xAPI data tab.
    # Remove them from definition_specs when on any other tab.
    if tab != DefaultDashboard.XAPI_TAB_ID:
        definition_specs = [
            spec for spec in definition_specs
            if spec.get('id') not in ('player', 'activity')
        ]
    controls = []
    if definition_specs:
        controls.extend(render_definition_filter_controls(
            definition_specs, df).children)
    if user_filters:
        controls.append(render_filter_controls(
            user_filters, tab, df, bool(edit_mode), include_add_slot=False,
            filter_entries=filter_entries))
    if edit_mode and key and (len(definition_specs) + len(user_filters)
                      < MAX_TOTAL_FILTERS):
        controls.append(html.Button(
            '+', id={'type': 'filter-add-slot', 'index': key}, n_clicks=0,
            title=I18n.t('filter.add'),
            style={'width': '32px', 'height': '32px', 'fontSize': '18px',
                   'border': f'2px dashed {BRAND_PRIMARY}',
                   'background': LIGHT_CARD, 'color': BRAND_PRIMARY,
                   'cursor': 'pointer', 'borderRadius': '6px'},
        ))
    return html.Div(controls, style={'display': 'flex', 'flexWrap': 'wrap',
                                     'alignItems': 'center', 'gap': '8px'})


def _pattern_index(prop_id, suffix):
    """Read the index of the pattern-matching component that triggered a callback."""
    try:
        return json.loads(prop_id.rsplit(suffix, 1)[0])['index']
    except (ValueError, KeyError, IndexError):
        return None


@callback(
    [
        Output('dashboard-pages', 'data'),
        Output('created-charts', 'data'),
        Output('page-filters', 'data'),
        Output('item-status', 'children'),
        Output('t-mon-tabs', 'value', allow_duplicate=True),
    ],
    [
        Input('page-add', 'n_clicks'),
        Input('page-rename', 'n_clicks'),
        Input({'type': 'page-delete', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input('item-add', 'n_clicks'),
        Input({'type': 'item-remove', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input({'type': 'page-filter', 'index': dash.dependencies.ALL}, 'value'),
        # A new selection restores any visualisations carried by the link.
        Input('output-t-mon', 'style'),
        Input('config-command', 'data'),
        # Edit mode: a confirmed tab removal and the always-visible new tab.
        Input({'type': 'tab-remove', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input('tab-remove-confirm', 'n_clicks'),
        Input(NEW_TAB_ADD_ID, 'n_clicks'),
    ],
    [
        State('t-mon-tabs', 'value'),
        State('edit-floater-target', 'data'),
        State('page-name-input', 'value'),
        State('page-icon-input', 'data'),
        State('item-kind', 'value'),
        State('item-chart-type', 'value'),
        State('item-column', 'value'),
        State('item-game', 'value'),
        State('item-target', 'value'),
        State('item-mode', 'value'),
        State('dashboard-pages', 'data'),
        State('created-charts', 'data'),
        State('page-filters', 'data'),
        State('url-t-mon', 'pathname'),
        # Which tab or item the edit-mode controls are acting on. Added after the
        # existing states so old direct callers keep their positional arguments.
        State('tab-remove-pending', 'data'),
        State('item-edit-index', 'data'),
        State('item-title', 'value'),
        State('item-xlabel', 'value'),
        State('item-ylabel', 'value'),
        State('item-y', 'value'),
        State('item-aggregation', 'value'),
        State('item-filter-name', 'value'),
        State('item-filter-hidden', 'value'),
        State('item-filter-target-tab', 'value'),
        State('item-filter-values', 'value'),
        State('graph-layout', 'value'),
        State('graph-rows', 'value'),
        State('graph-columns', 'value'),
        State('graph-vertical-count', 'value'),
        State('graph-horizontal-count', 'value'),
        State('graph-split-columns', 'value'),
        State('graph-split-counts-data', 'data'),
        State({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
        State('activity-filter-hidden', 'data'),
        State('default-graph-overrides', 'data'),
        State('url', 'pathname'),
        State('url-t-mon', 'pathname'),
        State('url-t-mon', 'search'),
    ],
    prevent_initial_call='initial_duplicate',
)
def update_page_state(page_add_n, page_rename_n, page_delete_n, item_add_n,
                      item_remove_n, filter_values,
                       panel_style, config_command,
                      # Dash passes every Input before every State. These three
                      # belong here, with the other Inputs, not after the States.
                      tab_remove_clicks, confirm_remove_n, new_tab_n,
                      tab, target, page_name, page_icon,
                      item_kind, item_chart_type, item_column, item_game,
                      item_target, item_mode,
                      pages, charts, filters, pathname,
                      pending_remove=None, item_edit_index=None,
                      item_title=None, item_xlabel=None, item_ylabel=None,
                      item_y=None, item_aggregation=None, item_filter_name=None,
                       item_filter_hidden=None, item_filter_target_tab=None,
                       item_filter_values=None, graph_layout=None, graph_rows=None,
                        graph_columns=None, vertical_count=None, horizontal_count=None,
                        split_columns=None, split_counts_data=None, split_counts=None,
                        current_hidden_activities=None, default_overrides=None,
                        app_path=None, dashboard_pathname=None,
                        dashboard_search=None):
    """
    The single writer of the user-tab, chart and filter stores.

    Each user-defined tab owns its charts and filters. All mutations go through
    this callback so stored data and the rendered controls stay consistent.
    """
    triggered = dash.callback_context.triggered
    triggered_prop_ids = [entry.get('prop_id', '') for entry in triggered]
    item_add_prop_id = next(
        (prop_id for prop_id in triggered_prop_ids
         if prop_id.startswith('item-add.')), '')
    item_add_triggered = bool(item_add_prop_id)
    # Dash may report multiple changed inputs in one callback request. Make the
    # submit button the active event when it is among them so chart creation is
    # not shadowed by another simultaneous UI update.
    triggered_prop_id = (item_add_prop_id or
                         (triggered_prop_ids[0] if triggered_prop_ids else ''))
    page_add_triggered = any('page-add.n_clicks' in prop_id
                              for prop_id in triggered_prop_ids)
    config_command_triggered = any('config-command.data' in prop_id
                                   for prop_id in triggered_prop_ids)
    pages = [dict(page) for page in (pages or []) if isinstance(page, dict)]
    charts = [spec for spec in (charts or []) if isinstance(spec, dict)]
    filters = [spec for spec in (filters or []) if isinstance(spec, dict)]
    # Ordinary tab interactions belong to the active tab. The editor target is
    # used only while saving a created/edited item, since it may refer to the
    # filter's owner even when displayed on a different tab.
    key = page_key(tab)
    if item_add_triggered and int(item_add_n or 0) > 0 and target is not None:
        target_page = str(target).rsplit('|', 1)[0]
        key = page_key(target_page) or key
    target_charts, target_filters = items_for_key(key, pages, charts, filters)
    status = ''
    has_data = False
    dashboard_changed = False
    selected_tab = no_update
    if config_command_triggered and (config_command or {}).get('config'):
        config = config_command['config']
        config_tabs = config.get('tabs') or []
        if isinstance(config_tabs, dict):
            imported_pages = list(config_tabs.get('custom') or [])
        else:
            imported_pages = [page for page in config_tabs if isinstance(page, dict)]
        imported_charts = []
        imported_filters = []
        if config_command.get('action') == 'append':
            known_ids = {str(page.get('id')) for page in pages}
            for page in imported_pages:
                page = dict(page)
                identifier = str(page.get('id') or new_page_id())
                if identifier in known_ids:
                    identifier = f"{identifier}-{new_page_id()[:4]}"
                page['id'] = identifier
                known_ids.add(identifier)
                pages.append(page)
            known_charts = {json.dumps(spec, sort_keys=True) for spec in charts}
            for spec in imported_charts:
                marker = json.dumps(spec, sort_keys=True)
                if marker not in known_charts:
                    charts.append(spec)
                    known_charts.add(marker)
            # Filters describe the view, not a chart: adding the same one twice
            # would narrow nothing twice and clutter the row.
            known_filters = {json.dumps(spec, sort_keys=True) for spec in filters}
            for spec in imported_filters:
                marker = json.dumps(spec, sort_keys=True)
                if marker not in known_filters:
                    filters.append(spec)
                    known_filters.add(marker)
        else:
            pages = imported_pages
            charts = imported_charts
            filters = imported_filters
            # Per-page layout is carried by each imported page; the legacy
            # top-level layout is not copied to all pages.
        # Loading a saved dashboard does not edit it. Explicit configuration
        # imports set ``persist`` and are saved after the stores are updated.
        dashboard_changed = bool(config_command.get('persist'))
        status = I18n.t('config.status')
        target_charts, target_filters = items_for_key(key, pages, charts, filters)

    if ('tab-remove-confirm' in triggered_prop_id
            and int(confirm_remove_n or 0) > 0 and pending_remove):
        # Only user-defined pages can be removed: built-in and reserved tabs have
        # no remove control, and the guard keeps a forged id from deleting them.
        removed = str(pending_remove)
        if removed not in (DefaultDashboard.XAPI_TAB_ID,):
            remaining = [page for page in pages if str(page.get('id')) != removed]
            if len(remaining) != len(pages):
                pages = remaining
                dashboard_changed = True
                status = I18n.t('config.status')

    if page_add_triggered and int(page_add_n or 0) > 0:
        # Submit takes priority if closing the floater and creating the tab
        # trigger this writer together.
        identifier = new_page_id()
        pages.append({
            'id': identifier,
            'name': str(page_name or f"{I18n.t('page.unnamed')} {len(pages) + 1}"),
            'icon': page_icon or DEFAULT_TAB_ICON_PATH,
            'charts': [], 'filters': [],
            'layout': page_layout_from_controls(
                graph_layout, graph_rows, graph_columns, vertical_count,
                horizontal_count, split_columns, split_counts or split_counts_data),
        })
        selected_tab = f'{PAGE_TAB_PREFIX}{identifier}'
        status = I18n.t('visual.added')
        dashboard_changed = True
    elif 'output-t-mon' in triggered_prop_id and panel_style == {"display": "block"}:
        charts = created_charts_from_url(pathname)
        filters = page_filters_from_url(pathname)
        # The working copies are the ones written back at the end, so a shared
        # link must fill them too rather than being overwritten by stale ones.
        target_charts, target_filters = charts, filters
    elif 'page-rename' in triggered_prop_id and int(page_rename_n or 0) > 0:
        page = page_by_key(pages, key)
        if page is not None:
            if page_name:
                page['name'] = str(page_name)[:80]
            page['icon'] = page_icon or page.get('icon') or DEFAULT_TAB_ICON_PATH
            page['layout'] = page_layout_from_controls(
                graph_layout, graph_rows, graph_columns, vertical_count,
                horizontal_count, split_columns, split_counts or split_counts_data)
            page['charts'] = reflow_chart_positions(page.get('charts') or [])
            status = I18n.t('visual.added')
            dashboard_changed = True
    elif 'page-delete' in triggered_prop_id and page_delete_n and max(page_delete_n) > 0:
        # A single button deletes the page that is open, not a page named by the
        # button's index. Built-in tabs cannot be deleted.
        active_key = page_key(tab)
        page = page_by_key(pages, active_key)
        if page is not None:
            pages = [candidate for candidate in pages if candidate is not page]
            status = I18n.t('visual.added')
            dashboard_changed = True
    elif 'item-remove' in triggered_prop_id and item_remove_n and max(item_remove_n) > 0:
        parts = str(_pattern_index(triggered_prop_id, '.n_clicks') or '').split(':')
        if len(parts) == 2 and parts[0] == 'chart':
            index = int(parts[1])
            if 0 <= index < len(target_charts):
                page_layout = (page_by_key(pages, key) or {}).get('layout') or {}
                target_charts = reflow_chart_positions(
                    target_charts[:index] + target_charts[index + 1:],
                    page_layout, reset_grid=True)
                status = I18n.t('visual.added')
                dashboard_changed = True
        elif len(parts) >= 3 and parts[-2] == 'filter':
            index = int(parts[-1])
            owner_key = ':'.join(parts[:-2])
            if owner_key and owner_key != 'shared' and not owner_key.startswith(PAGE_TAB_PREFIX):
                owner_key = f'{PAGE_TAB_PREFIX}{owner_key}'
            owner_page = page_by_key(pages, owner_key)
            owner_filters = owner_page.get('filters', []) if owner_page else filters
            if 0 <= index < len(owner_filters):
                owner_filters = owner_filters[:index] + owner_filters[index + 1:]
                if owner_page:
                    owner_page['filters'] = owner_filters
                    if owner_page is page_by_key(pages, key):
                        target_filters = owner_filters
                else:
                    filters = owner_filters
                    target_filters = owner_filters
                status = I18n.t('visual.added')
                dashboard_changed = True
    elif 'page-filter' in triggered_prop_id:
        raw_index = _pattern_index(triggered_prop_id, '.value')
        parts = str(raw_index or '').split(':')
        owner_key = ':'.join(parts[:-1])
        if len(parts) >= 2 and owner_key:
            if owner_key != 'shared' and not owner_key.startswith(PAGE_TAB_PREFIX):
                owner_key = f'{PAGE_TAB_PREFIX}{owner_key}'
            index = int(parts[-1])
            owner_page = page_by_key(pages, owner_key)
            owner_filters = owner_page.get('filters', []) if owner_page else filters
            if 0 <= index < len(owner_filters):
                spec = dict(owner_filters[index])
                spec['values'] = ([value for value in filter_values or [] if value]
                                  if isinstance(filter_values, list)
                                  else [filter_values] if filter_values else [])
                owner_filters[index] = normalise_filter(spec) or spec
                if owner_page:
                    owner_page['filters'] = owner_filters
                    if owner_page is page_by_key(pages, key):
                        target_filters = owner_filters
                else:
                    filters = owner_filters
                    target_filters = owner_filters
                status = I18n.t('visual.added')
                dashboard_changed = True
    elif (item_add_triggered and int(item_add_n or 0) > 0
          and not _default_edit_key(item_edit_index)):
        # A default graph is edited into the override store, not into the page's
        # charts, so this writer leaves the stores exactly as they were.
        kind = item_kind or 'generic'
        labels = {'title': item_title, 'x_label': item_xlabel,
                  'y_label': item_ylabel}
        filter_was_edited = False
        if kind in ('filter-multi', 'filter-single'):
            edited_filter = (str((item_edit_index or {}).get('index') or '')
                             if isinstance(item_edit_index, dict) else '')
            filter_owner = None
            old_filter = {}
            filter_index = None
            if edited_filter.startswith('filter:'):
                owner_and_index = edited_filter[len('filter:'):]
                owner_id, separator, raw_filter_index = owner_and_index.rpartition(':')
                if separator:
                    filter_owner = None if owner_id == 'shared' else owner_id
                else:
                    raw_filter_index = owner_and_index
                try:
                    filter_index = int(raw_filter_index)
                    owner_page = page_by_key(pages, filter_owner) if filter_owner else None
                    owner_filters = owner_page.get('filters', []) if owner_page else filters
                    old_filter = owner_filters[filter_index]
                except (ValueError, IndexError):
                    filter_index = None
                    owner_page = None
                    owner_filters = []
            filter_values = (item_filter_values if isinstance(item_filter_values, list)
                             else [item_filter_values] if item_filter_values else [])
            spec = normalise_filter({
                **old_filter,
                'column': item_column,
                'mode': 'multi' if kind == 'filter-multi' else 'single',
                'name': item_filter_name,
                'hidden': bool(item_filter_hidden and 'hidden' in item_filter_hidden),
                'target_tab': ([str(value).removeprefix(PAGE_TAB_PREFIX)
                                for value in item_filter_target_tab]
                               if isinstance(item_filter_target_tab, list)
                               else [str(item_filter_target_tab).removeprefix(PAGE_TAB_PREFIX)]
                               if item_filter_target_tab else
                               [str(target or '').removeprefix(PAGE_TAB_PREFIX)]),
                'values': (filter_values if item_filter_hidden
                           and 'hidden' in item_filter_hidden else []),
            })
            if spec is not None and filter_index is not None:
                owner_filters[filter_index] = spec
                if owner_page:
                    owner_page['filters'] = owner_filters
                else:
                    filters = owner_filters
                if not filter_owner or filter_owner == key:
                    target_filters = owner_filters
                status = I18n.t('visual.added')
                filter_was_edited = True
                dashboard_changed = True
            elif spec is not None:
                target_tab_id = spec.get('target_tab') or str(key or '').removeprefix(PAGE_TAB_PREFIX)
                assigned_count = len(filters_for_tab(
                    target_tab_id, pages, filters)) if target_tab_id else len(target_filters)
                if assigned_count >= MAX_TOTAL_FILTERS or len(target_filters) >= MAX_PAGE_FILTERS:
                    status = I18n.t('visual.max_filters')
                else:
                    target_filters = target_filters + [spec]
                    status = I18n.t('visual.added')
                    filter_was_edited = True
                    dashboard_changed = True
        else:
            spec = None
        if kind not in ('filter-multi', 'filter-single'):
            # The floater's chosen chart type is the kind itself. The hidden
            # item-chart-type keeps the other creation paths working.
            chart_kind = kind if kind in CHART_TYPES else (item_chart_type or 'bar')
            spec = normalise_spec({
                'type': chart_kind, 'x': item_column,
                'y': item_y or COUNT_LABEL,
                'aggregation': item_aggregation or 'count',
                **labels,
            })
        if not filter_was_edited:
            if spec is None:
                status = I18n.t('visual.no_column')
            else:
                is_filter = 'column' in spec and 'mode' in spec
                current = target_filters if is_filter else target_charts
                limit = MAX_PAGE_FILTERS if is_filter else MAX_CREATED_CHARTS
                edit = item_edit_index if isinstance(item_edit_index, dict) else {}
                edit_kind, separator, raw_index = str(edit.get('index') or '').partition(':')
                if separator and edit_kind in ('chart', 'filter'):
                    # Editing replaces the item in place; the cap that applies to an
                    # add does not reject changing one that is already there.
                    try:
                        index = int(raw_index)
                    except ValueError:
                        index = -1
                    if 0 <= index < len(current):
                        current[index] = spec
                        if not is_filter:
                            current = reflow_chart_positions(current)
                        status = I18n.t('visual.added')
                        dashboard_changed = True
                    else:
                        status = I18n.t('visual.no_column')
                    if is_filter:
                        target_filters = current
                    else:
                        target_charts = current
                elif is_filter and (len(current) + len(definition_filters(
                        *default_tab_page(tab), {})) >= MAX_TOTAL_FILTERS):
                    # Definition filters (all-tabs and this-tab) count towards the
                    # same per-page cap as the ones a user adds.
                    status = I18n.t('visual.max_filters')
                elif len(current) >= limit:
                    status = I18n.t('visual.max_filters' if is_filter else 'visual.max_charts')
                elif is_filter:
                    target_filters = current + [spec]
                    status = I18n.t('visual.added')
                    dashboard_changed = True
                else:
                    position = None
                    if isinstance(target, str):
                        try:
                            slot_key, raw_position = target.rsplit('|', 1)
                            if slot_key == (key or ''):
                                position = int(raw_position)
                        except (ValueError, TypeError):
                            position = None
                    insert_at = (min(max(position, 0), len(current))
                                 if position is not None else len(current))
                    spec['position'] = insert_at
                    active_page_for_layout = page_by_key(pages, key) or {}
                    spec['row'], spec['column'] = chart_grid_location(
                        insert_at, active_page_for_layout.get('layout') or {})
                    target_charts = reflow_chart_positions(
                        current[:insert_at] + [spec] + current[insert_at:],
                        active_page_for_layout.get('layout') or {}, reset_grid=True)
                    status = I18n.t('visual.added')
                    dashboard_changed = True

    page = page_by_key(pages, key)
    if page is not None:
        page['charts'] = target_charts[:MAX_CREATED_CHARTS]
        page['filters'] = target_filters[:MAX_PAGE_FILTERS]
    else:
        charts = target_charts[:MAX_CREATED_CHARTS]
        filters = target_filters[:MAX_PAGE_FILTERS]
    if 'page-filter' in triggered_prop_id:
        dashboard_changed = True
    for page in pages:
        if isinstance(page, dict):
            page['filters'] = (page.get('filters') or [])[:MAX_PAGE_FILTERS]
    pages = pages[:12]
    charts = charts[:MAX_CREATED_CHARTS]
    filters = filters[:MAX_PAGE_FILTERS]
    if dashboard_changed:
        try:
            # The inner dashboard Location can hold a route such as
            # `/dashboard/default`, while the outer Location carries the
            # SIMVA identity needed for persistent storage. Try both paths so
            # edits are still saved when the inner route is present.
            identity = (dashboard_context(app_path)
                        or dashboard_context(dashboard_pathname)
                        or dashboard_context(pathname))
        except (TypeError, ValueError) as error:
            identity = None
            status = f"{I18n.t('dashboard.save_error')}: {error}"
        if identity is None:
            status = I18n.t('dashboard.save_error')
        else:
            simlet_id, session_id, dashboard_id = identity
            active_page_tab = (selected_tab if selected_tab is not no_update else tab)
            active_page = page_by_key(pages, active_page_tab)
            if 'page-add' in triggered_prop_id or 'page-rename' in triggered_prop_id:
                layout_values = page_layout_from_controls(
                    graph_layout, graph_rows, graph_columns, vertical_count,
                    horizontal_count, split_columns,
                    split_counts or split_counts_data)
                if active_page is not None:
                    active_page['layout'] = layout_values
            query = dashboard_search or pathname or ''
            try:
                actors = json.loads(get_value_from_url(query, 'actor=') or '[]')
            except (TypeError, ValueError):
                actors = []
            try:
                objects = json.loads(get_value_from_url(query, 'object=') or '[]')
            except (TypeError, ValueError):
                objects = []
            document = build_document(
                charts=charts, filters=filters,
                pages=pages,
                layout={},
                header={'actor.name': actors, 'object.id': objects},
                hidden=current_hidden_activities or [],
                active_tab=(selected_tab if selected_tab is not no_update else tab),
                default_graph_overrides=default_overrides or {},
            )
            try:
                save_dashboard(dashboard_id, document, simlet_id, session_id)
                status = I18n.t('dashboard.saved')
            except (OSError, TypeError, ValueError) as error:
                # The Dash stores remain usable, but the user must know the
                # successful-looking edit was not persisted to disk.
                status = f"{I18n.t('dashboard.save_error')}: {error}"
    print(f"Pages: {len(pages)} - charts: {len(charts)} - filters: {len(filters)} "
          f"- triggered={triggered_prop_id}")
    return (pages, charts, filters, status, selected_tab)


def filterObjectIdDependingTab(df, value, tab):
    """Filter object ids by the activity type defined in the tab definition.

    Reads the ``object_filter`` field from the tab definition in
    DASHBOARD_DEFINITION instead of hardcoding tab ids to activity types.
    """
    tab_def, _ = default_tab_page(tab)
    object_type = None
    if tab_def is not None:
        object_type = tab_def.get("object_filter")
    if object_type is not None:
        vals = df.loc[df["object.definition.type"] == object_type]["object.id"].unique()
    else:
        vals = value
    return vals

@callback(
    [
        Output('url-t-mon', 'search', allow_duplicate=True),
        Output('tabs-content', 'children'),
     ],
     Input('t-mon-tabs', 'value'),
     # Bumped by the poller only when new statements arrived, so a tick with no new
     # data leaves this untouched and nothing is redrawn.
     Input("lrs-data-version", "data"),
    # The activities left out of the view, so clicking one of the buttons redraws
    # whatever tab is open with the statements of the remaining activities.
    Input("activity-filter-hidden", "data"),
    # The charts to draw, so adding or removing one shows it without another round trip.
    Input("created-charts", "data"),
    Input('graph-layout', 'value'),
    Input('graph-vertical-count', 'value'),
    Input('graph-horizontal-count', 'value'),
    Input('graph-rows', 'value'),
    Input('graph-columns', 'value'),
    Input('graph-page', 'value'),
    Input('graph-split-columns', 'value'),
    Input({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
    # The filters of the open page and the named pages the user has made. Both
    # are reads here: the stores have a single writer in update_page_state.
    Input('page-filters', 'data'),
    Input('dashboard-pages', 'data'),
    # Selected values of the dashboard-definition filters. It is dialogue, not
    # user-page state, so changing one redraws only the definition's graphs.
    Input('definition-filters', 'data'),
    # Entering or leaving edit mode changes which controls the page renders.
    Input('edit-mode', 'data'),
    # An administrator's edits of the default graphs, applied instead of the
    # definition's own figure without rewriting the deployed JSON file.
    Input('default-graph-overrides', 'data'),
    State('activity-filter-hidden', 'data'),
    State('url-t-mon', 'search'),
    prevent_initial_call='initial_duplicate',
)
def update_output(tab, lrs_data_version=None, hidden_activities=None, created_charts=None,
                  graph_layout='one', vertical_count=3, horizontal_count=2,
                  graph_rows=3, graph_columns=2, graph_page=1, split_columns=2,
                  split_counts=None, page_filters=None, dashboard_pages=None,
                  definition_filter_values=None, edit_mode=False,
                  default_overrides=None, panel_style=None, simlet_name=None,
                  session_name=None, app_path=None, current_pathname=None,
                  current_hidden_activities=None, current_search=None):
    ctx = dash.callback_context
    triggered=ctx.triggered
    triggered_prop_id = ctx.triggered[0]['prop_id']
    res=f"Triggered : {triggered} - {triggered_prop_id}"
    print(res)
    if tab is None or tab == '':
        # No visualization chosen yet: show where the user is and wait. The
        # activity buttons stay above this panel. A chosen tab must always fall
        # through, including in the upload dashboard.
        content = html.Div(render_homepage_content(), style={'padding': '20px'})
        return (no_update, content)

    def publish_url(query):
        # An uploaded file is local to this page; writing a relative tab query
        # would replace `/dashboard/upload` in the URL and reset the tab on the
        # next load. Leave the dashboard URL alone in that mode.
        if app_path and '/dashboard/upload' in app_path:
            return no_update
        if 't-mon-tabs' in triggered_prop_id:
            # Tab selection itself is the state update; do not write back into
            # the same Location and trigger a pathname/search feedback cycle.
            return no_update
        return url_output(panel_style, query, current_search)
    # Normalize the JSON data to a pandas DataFrame
    if ('t-mon-tabs' in triggered_prop_id or 'dashboard-pages' in triggered_prop_id
            or 'lrs-data-version' in triggered_prop_id
            or 'activity-filter-hidden' in triggered_prop_id or 'created-charts' in triggered_prop_id
            or 'page-filters' in triggered_prop_id or 'dashboard-pages' in triggered_prop_id
            or 'definition-filters' in triggered_prop_id or 'edit-mode' in triggered_prop_id
            or 'default-graph-overrides' in triggered_prop_id
            or 'graph-layout' in triggered_prop_id
            or 'graph-vertical-count' in triggered_prop_id
            or 'graph-horizontal-count' in triggered_prop_id
            or 'graph-rows' in triggered_prop_id or 'graph-columns' in triggered_prop_id
            or 'graph-page' in triggered_prop_id
            or 'graph-split-columns' in triggered_prop_id
            or 'graph-split-count' in triggered_prop_id):
        # Default empty values when no statements are available.
        df = pd.DataFrame()
        filtered_df = pd.DataFrame()
        activity_ids = []
        active_charts, active_filters = [], []
        tab_def, page_def = None, None
        # A saved custom-page chart must remain rendered even when the current
        # statement set is empty (for example before data loads or after a
        # selection is cleared). The chart builder supplies its no-data figure;
        # do not let the empty-data branch hide the chart and leave only the +.
        saved_page = page_by_key(dashboard_pages, tab) if isinstance(tab, str) else None
        if saved_page is not None:
            active_charts = list(saved_page.get('charts') or [])
            active_filters = [spec for _, _, spec in filters_for_tab(
                tab, dashboard_pages, page_filters)]
        selected = (definition_filter_values
                    if isinstance(definition_filter_values, dict) else {})
        chart_df = pd.DataFrame()
        has_data = False

        if app_path and saved_page is None:
            # Links can carry charts and filters for legacy/shared dashboards.
            # A saved custom page is authoritative, however: its persisted items
            # must not be overwritten by an empty (or stale) URL while data loads.
            active_charts = created_charts_from_url(app_path)
            active_filters = page_filters_from_url(app_path)

        if len(TMonWidgets.xapiData) > 0:
            df = pd.json_normalize(TMonWidgets.xapiData)
            df = resolve_actor_name_column(df)
            # Narrow the data to the activities that are on before anything reads it, so
            # the charts, the table and the choice lists of the dropdowns all describe
            # the same view instead of the whole session.
            df, activity_ids = filter_df_by_activities(df, hidden_activities)
            # The dashboard's own filters (definition filters and page filters)
            # narrow the view from here on; there is no header selector dictating
            # a second narrowing on the same columns.
            filtered_df = df
            # Every user tab owns its charts and filters. URL-provided visual
            # specs remain a fallback for links until a matching tab is selected.
            active_charts, active_filters = items_for_key(
                page_key(tab), dashboard_pages, created_charts, page_filters)
            if tab.startswith(PAGE_TAB_PREFIX):
                active_filters = [spec for _, _, spec in filters_for_tab(
                    tab, dashboard_pages, page_filters)]
            tab_def, page_def = default_tab_page(tab)
            selected = (definition_filter_values
                        if isinstance(definition_filter_values, dict) else {})
            if tab_def is not None and tab_def['id'] != DefaultDashboard.XAPI_TAB_ID:
                # A default page is narrowed in the ADR's order: statements,
                # header selectors, dashboard filters, tab filters, page filters.
                chart_df = DefaultDashboard.apply_filters(
                    filtered_df, definition_filters(tab_def, page_def, selected))
            elif tab.startswith(PAGE_TAB_PREFIX):
                assigned_filters = [spec for _, _, spec in filters_for_tab(
                    tab, dashboard_pages, page_filters)]
                chart_df = apply_page_filters(filtered_df, assigned_filters)
            else:
                chart_df = filtered_df
            has_data = True

        if tab == 'home_tab':
            # The simlet grid lives in the SIMVA browser's studies list,
            # never in a dashboard. A local upload has no SimVA studies.
            tab_content = html.Div(render_homepage_content())
        elif len(df) == 0 and has_data:
            # Deactivating the last activity empties the view on purpose. Say so
            # rather than opening a tab of empty charts with no hint why. The link
            # still carries the choice, since that is what brings the view back.
            new_query_params = {'tab': tab}
            if hidden_activities:
                new_query_params[HIDDEN_ACTIVITIES_PARAM] = ",".join(hidden_activities)
            return (
                publish_url(urlencode(new_query_params)),
                html.Div(html.Div([
                    html.H3('No activity is on'),
                    html.P(
                        f"All {len(activity_ids)} activities of this session are deactivated, so there "
                        "is nothing to plot. Use the All button above to bring them back."
                    ),
                ])),
            )
        elif tab_def is not None and tab_def['id'] == DefaultDashboard.XAPI_TAB_ID:
            # The audit tab ignores dashboard filters: it shows the full set
            # of statements the header and activity controls left in view.
            tab_content = render_xapi_data_tab(tab_def, filtered_df)
        elif tab == 'data_tab':
            # Legacy link to the data tab when running on the fallback tabs.
            tab_content = render_xapi_data_tab(
                {'markdown': ''}, filtered_df)
        elif tab.startswith(PAGE_TAB_PREFIX):
            page = page_by_key(dashboard_pages, tab)
            name = str((page or {}).get('name') or I18n.t('page.unnamed'))
            tab_filters = [spec for _, _, spec in filters_for_tab(
                tab, dashboard_pages, page_filters)]
            page_layout = (page or {}).get('layout') or {}
            tab_content = html.Div([html.H3(name)] + render_page_items(
                chart_df, active_charts, tab_filters, tab, edit_mode,
                show_filters=False, layout=page_layout, page_id=tab))
        elif tab == DefaultDashboard.XAPI_TAB_ID:
            # xAPI data table is always available in edit mode so administrators
            # can inspect raw statements. Load the definition directly since
            # DASHBOARD_DEFINITION may be None.
            xapi_def = DefaultDashboard.load().get("xapi_data_tab", {})
            tab_content = render_xapi_data_tab(xapi_def, filtered_df)
        elif tab_def is not None:
            # Only render default definition tabs that the user has saved
            # in their dashboard pages. User-created dashboards start empty;
            # default tabs (Progress, Videos, etc.) are not shown unless the
            # user explicitly adds them.
            saved_page_ids = {p.get("id") for p in (dashboard_pages or [])}
            if tab_def.get("id") in saved_page_ids:
                # A default definition tab (progress, video, etc.) uses the
                # render_default_page renderer with its own graphs and filters.
                tab_content = render_default_page(
                    tab_def, page_def, filtered_df, chart_df, selected,
                    edit_mode=edit_mode, admin=is_admin(),
                    overrides=default_overrides, show_filters=False)
            else:
                tab_content = html.Div()
        else:
            tab_content = html.Div()
        new_query_params = { 'tab': tab }
        if hidden_activities and len(hidden_activities)>0:
            # Only written when something is hidden, so a link to a whole session
            # stays the short one it is without the parameter.
            new_query_params[HIDDEN_ACTIVITIES_PARAM]=",".join(hidden_activities)
        if active_charts:
            # The charts a link carries, in the order they are drawn.
            encoded = [encode_spec(spec) for spec in active_charts]
            described = [value for value in encoded if value]
            if described:
                new_query_params[CREATED_CHARTS_PARAM]=",".join(described)
        filters_in_url = encode_filters(active_filters)
        if filters_in_url:
            # The definition and the selected values travel in the link so
            # a shared page opens with the same narrowed view.
            new_query_params[PAGE_FILTER_PARAM]=filters_in_url
        print(f"Query param url:{new_query_params}")
        # Construct a new query string with unique parameters
        new_query_string = urlencode(new_query_params, safe=" ")
        print(f"new_query_string: {new_query_string}")
        if tab_def is not None and page_def is not None:
            # A definition page carries its own arrangement, or inherits it
            # from its tab and then the dashboard. The UI controls keep their
            # values for user-created pages, where they are the author's tool.
            arrangement = DefaultDashboard.layout_for(
                page_def.get('layout'), DASHBOARD_DEFINITION, tab_def)
            graph_layout = arrangement['graph-layout']
            graph_rows = arrangement['graph-rows']
            graph_columns = arrangement['graph-columns']
            graph_page = arrangement['graph-page']
            split_columns = arrangement.get('graph-split-columns', 2)
            split_counts = arrangement.get('graph-split-counts', [2, 2])
        elif tab.startswith(PAGE_TAB_PREFIX):
            # Each custom tab owns its saved layout. Only a direct layout-choice
            # change previews the live editor value; other redraws restore the
            # saved page arrangement even while edit mode remains active.
            if 'graph-layout.value' not in triggered_prop_id:
                page = page_by_key(dashboard_pages, tab) or {}
                arrangement = page.get('layout') or {}
                # Missing settings use per-page defaults, never controls left
                # over from the previously selected tab.
                graph_layout = arrangement.get('graph-layout', 'one')
                graph_rows = arrangement.get('graph-rows', 3)
                graph_columns = arrangement.get('graph-columns', 2)
                graph_page = arrangement.get('graph-page', 1)
                vertical_count = arrangement.get(
                    'graph-vertical-count', graph_rows if graph_layout == 'vertical' else 3)
                horizontal_count = arrangement.get(
                    'graph-horizontal-count', graph_columns if graph_layout == 'horizontal' else 2)
                split_columns = arrangement.get('graph-split-columns', 2)
                split_counts = arrangement.get('graph-split-counts', [2, 2])
        if graph_layout == 'vertical':
            graph_rows = vertical_count
        elif graph_layout == 'horizontal':
            graph_columns = horizontal_count
        tab_content = arrange_graphs(
            tab_content, graph_layout, graph_rows, graph_columns, graph_page,
            split_columns, split_counts, edit_mode=bool(edit_mode))
        # The pathname is stable; replace the search component with the current
        # tab state. This also normalizes legacy URLs that accumulated `?tab=`
        # fragments on every render instead of letting them grow indefinitely.
        if 't-mon-tabs' in triggered_prop_id:
            published_search = no_update
        else:
            published_search = publish_url(new_query_string)
        return (published_search, tab_content)
    else:
        raise PreventUpdate

# Design tokens from TMON.figcraft
# Brand colors
BRAND_PRIMARY = "#078493"
BRAND_SOFT = "#8ec8c7"
# The orange of the T-Mon logo, used for the top bar.
BRAND_ORANGE = "#ff8f22"
TEXT_PRIMARY = "#fff"
TEXT_SECONDARY = "#3c6d7a"
SURFACE_SUNKEN = "#e8e5e2"

# Original design tokens
# Figma design tokens from TMON.figcraft
DARK_BACKGROUND = "#1e1e1e"
LIGHT_CARD = "#fcfcfc"
INTER_FONT = "Inter"
SIDEBAR_HEIGHT = 108
# Enough room for the logo and wordmark alongside the login controls.
TOP_BAR_HEIGHT = 40  # compact version of the SIMVA front-end's 3rem bar
# Dark text on a white button reads well on the orange bar.
HEADER_BUTTON_STYLE = {
    'backgroundColor': '#fff',
    'border': f'1px solid {DARK_BACKGROUND}',
    'borderRadius': '4px',
    'color': DARK_BACKGROUND,
    'fontFamily': INTER_FONT,
    'fontSize': 13,
    'padding': '6px 14px',
    'cursor': 'pointer',
}

# The SIMVA-style header treats its controls as plain nav items, not raised
# buttons. Kept here so the Account callback can restate the style when it
# hides or shows the control.
HEADER_NAV_BUTTON_STYLE = {
    'background': 'none',
    'border': 'none',
    'color': '#000',
    'fontFamily': 'sans-serif',
    'fontSize': 14,
    'fontWeight': 'bold',
    'padding': '0',
    'cursor': 'pointer',
    'whiteSpace': 'nowrap',
}

# Simlet tiles design
SIMLET_TILE_WIDTH = 250
# The tile now carries the simlet metadata as well as its name, so it needs room
# for the dates, counts and tags below the heading.
SIMLET_TILE_HEIGHT = 240
SIMLET_TILE_MARGIN = 16
SIMLET_TITLE_MAX_LINES = 2

# The brand in the header links back to the T-Mon landing page.
TMON_HOME_URL = "https://tmon.external.test/"


def build_header(with_login=False, lang=None):
    """
    Build the sticky top bar shared by the T-Mon apps.

    The bar follows the SIMVA front-end header: bold black sans-serif text on
    an orange strip, logo and product name on the left, and a right-hand nav
    with Contact us, the signed-in user, Account and a black Login/Logout pill.
    The callback-owned ids are kept exactly as before, so the SIMVA login
    callbacks work wherever those controls sit in the layout.

    Args:
        with_login (bool): Include the SIMVA login/account controls.

    Returns:
        html.Div: The header, pinned to the top of the viewport.
    """
    link_style = {
        'display': 'flex', 'alignItems': 'center', 'height': '100%',
        'textDecoration': 'none', 'color': '#000', 'fontWeight': 'bold',
        'fontFamily': 'sans-serif', 'fontSize': 12, 'whiteSpace': 'nowrap',
    }
    icon_style = {'height': '1.2rem', 'width': 'auto', 'marginRight': '0.35rem'}
    item_style = {
        'display': 'flex', 'alignItems': 'center', 'height': '100%',
        'padding': '0 0.5rem', 'borderLeft': '1px solid #000',
    }

    brand = html.Div([
        html.A(I18n.t('navigation.return'), id='return-button', href='',
               style={'display': 'none', 'marginRight': '14px',
                      'fontFamily': 'sans-serif', 'fontSize': 12,
                      'fontWeight': 'bold', 'color': '#000',
                      'textDecoration': 'none'}),
        html.A([
            html.Img(
                src=LOGO_SRC, alt='T-Mon logo',
                style={'height': '1.6rem', 'width': 'auto', 'marginRight': '0.35rem'},
            ),
            html.Span('Txmon - The xAPI Trace Monitor', style={
                'fontFamily': 'sans-serif', 'fontSize': 12,
                'fontWeight': 'bold', 'color': '#000', 'whiteSpace': 'nowrap',
            }),
        ], href=TMON_HOME_URL, style=dict(link_style, border='none', padding='0')),
    ], className='header-left',
        style={'display': 'flex', 'alignItems': 'center', 'height': '100%'})

    # No value at build time: the language callback fills it from the session
    # (or the `lng` URL) so a remembered choice is shown as selected.
    language = lang
    items = [
        html.Li(dcc.Dropdown(
            id='header-language', clearable=False,
            options=[{'label': label, 'value': code}
                     for code, label in I18n.SUPPORTED_LANGUAGES.items()],
            value=language,
            style={'width': '110px', 'fontSize': 12}),
            style=dict(item_style, borderLeft='none', paddingRight='0.5rem')),
        html.Li(html.A([
            html.Img(src=CONTACT_ICON_SRC, style=icon_style),
            html.Span(I18n.t('header.contact.title'), id='header-contact-label'),
        ], href='https://www.e-ucm.es/es/people/', target='_blank',
            rel='noopener noreferrer', style=link_style),
            style=dict(item_style, paddingRight='0.5rem')),
    ]

    # Keep these ids exactly: the login/account callbacks in SimvaBrowserWidget
    # target them, wherever the controls are placed in the layout. The account
    # item shows only the username and is hidden while logged out.
    if with_login:
        items.append(html.Li([
            html.Img(src=USER_ICON_SRC, style=icon_style),
            html.Button('', id='account-button', n_clicks=0,
                        className='header-account-button',
                        style=dict(HEADER_NAV_BUTTON_STYLE, fontSize=12)),
            html.Div(id='account', children=[]),
        ], id='header-account-item', style=item_style))

    items.append(html.Li([
        html.Img(src=POWER_ICON_SRC, style=dict(icon_style, filter='invert(100%)',
                                                marginRight='0.35rem')),
        html.Button(I18n.t('header.login.title') if not with_login else I18n.t('header.logout.title'),
                    id='login-logout-button', n_clicks=0,
                    className='header-login-button',
                    style=dict(HEADER_NAV_BUTTON_STYLE, color='#fff', fontSize=12)),
    ], className='login' if not with_login else 'logout', style={
        'display': 'flex', 'alignItems': 'center', 'height': '100%',
        'backgroundColor': '#000', 'color': '#fff', 'borderLeft': '1px solid #000',
        'padding': '0 0.7rem 0 0.5rem',
    }))

    right_children = [html.Ul(items, style={
        'display': 'flex', 'alignItems': 'center', 'height': '100%',
        'listStyle': 'none', 'margin': 0, 'padding': 0,
    })]
    if with_login:
        right_children.append(html.Div(
            id='main-login', children=[
                html.Div(id='login-logout'),
                # Kept for the existing status callback, never shown: the
                # username now lives in the account item above.
                html.Div(id='connection-status', children='',
                         style={'display': 'none'}),
            ], style={'display': 'none'}))

    children = [
        brand,
        html.Div(right_children, className='header-right', style={
            'display': 'flex', 'alignItems': 'center', 'height': '100%',
            'marginLeft': '1rem', 'textAlign': 'center',
        }),
    ]

    return html.Div(children, className='header', style={
        'position': 'sticky',
        'top': 0,
        'zIndex': 100,
        'display': 'flex',
        'alignItems': 'center',
        'justifyContent': 'space-between',
        'flexWrap': 'nowrap',
        'height': f'{TOP_BAR_HEIGHT}px',
        'padding': '0.5rem',
        'backgroundColor': BRAND_ORANGE,
        'color': '#000',
        'margin': '0',
        'boxShadow': '0px 0px 0.3rem 0.15rem rgba(0,0,0,0.3)',
    })


# Kept for the local file-upload app, which needs the brand but no login controls.
TMonHeader = build_header()
# The SIMVA app shares the same bar with its login controls attached.
TMonSimvaHeader = build_header(with_login=True)

TMonSidebar=html.Div(id='sidebar', children=[])  # Will be populated by callbacks


def tab_icon(path):
    """A monochrome SVG data URI for a dashboard tab, in the SIMVA icon style."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'fill="none" stroke="#1e1e1e" stroke-width="2" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="{path}"/></svg>'
    )
    return 'data:image/svg+xml;base64,' + base64.b64encode(
        svg.encode('utf-8')).decode('ascii')


# value, label key (English default), SVG path. The HomePage tab is only shown
# outside a session dashboard, but it stays in the layout so callbacks keep
# targeting a stable id.
DASHBOARD_TABS = [
    ('home_tab', 'HomePage', 'M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z'),
    ('data_tab', 'xAPI Data', 'M4 4h16v16H4zM4 10h16M10 4v16')
]

# The deployed JSON file is the sole source of the default dashboard's graphs.
# The tab ids above stay available only when that file is missing or invalid, so
# a bad deployment is loud but does not leave the application without any tabs.
try:
    DASHBOARD_DEFINITION = DefaultDashboard.load()
except DefaultDashboard.DashboardDefinitionError as error:
    logging.getLogger(__name__).warning(
        "Default dashboard definition could not be loaded; using compatibility tabs: %s",
        error)
    DASHBOARD_DEFINITION = None

def return_target(pathname):
    """The page one level up from ``pathname``, or None at the studies list."""
    if not pathname or pathname == '/':
        return None
    if '/dashboard/upload' in pathname:
        return '/'
    if pathname.startswith('/simlet/'):
        parts = [part for part in pathname.split('/') if part and '=' not in part]
        if '/session/' in pathname and len(parts) >= 4:
            return f'/simlet/{parts[1]}'
        return '/'
    # Analysis paths are /<simlet>/<session>/...; go back to the simlet.
    parts = [part for part in pathname.split('/')
             if part and '=' not in part and part not in ('dashboard', 'default')]
    if len(parts) >= 2:
        return f'/simlet/{parts[0]}'
    if len(parts) == 1:
        return '/'
    return None


def live_updates_style(pathname):
    """Show the footer poll controls only in a SIMVA dashboard, not elsewhere."""
    if not pathname or '/dashboard' not in pathname:
        return {'display': 'none'}
    if '/dashboard/upload' in pathname:
        return {'display': 'none'}
    return {'display': 'flex', 'alignItems': 'center'}


GRAPH_LAYOUT_OPTIONS = [
    ('one', 'graphs.one'),
    ('vertical', 'graphs.vertical'),
    ('horizontal', 'graphs.horizontal'),
    ('grid', 'graphs.grid'),
    ('split', 'graphs.split'),
]

MAX_GRAPHS_PER_PAGE = 12


def layout_preview(layout):
    """A compact visual example of the arrangement selected in the page editor."""
    if layout == 'one':
        rows = [['1']]
    elif layout == 'vertical':
        rows = [['1'], ['2'], ['3']]
    elif layout == 'horizontal':
        rows = [['1', '2']]
    elif layout == 'split':
        return html.Div([
            html.Div([html.Span('1'), html.Span('2')], style={
                'display': 'flex', 'flexDirection': 'column', 'gap': '3px',
                'flex': '1'}),
            html.Div([html.Span('3')], style={'flex': '1'}),
        ], style={'display': 'flex', 'gap': '3px', 'width': '54px', 'height': '36px'})
    else:  # grid: three rows by two columns
        rows = [['1', '2'], ['3', '4'], ['5', '6']]
    return html.Div([
        html.Div([html.Span(number, style={
            'border': f'1px solid {BRAND_PRIMARY}', 'borderRadius': '2px',
            'fontSize': '8px', 'textAlign': 'center', 'lineHeight': '13px',
            'minWidth': '14px', 'height': '13px', 'boxSizing': 'border-box',
            'flex': '1'}) for number in row],
                 style={'display': 'flex', 'gap': '3px'})
        for row in rows
    ], style={'display': 'flex', 'flexDirection': 'column', 'gap': '3px',
              'width': '54px', 'height': '36px', 'justifyContent': 'center'})


def _is_graph_item(item):
    """A chart is a bare graph or a wrapper holding one (created charts have a
    title and a remove button beside the figure)."""
    if isinstance(item, dcc.Graph):
        return True
    if isinstance(item, html.Div):
        children = item.children
        children = children if isinstance(children, (list, tuple)) else [children]
        return any(_is_graph_item(child) for child in children)
    return False


def _is_add_slot(item):
    """The + button that opens the creation popup."""
    identifier = getattr(item, 'id', None)
    return (isinstance(item, html.Button) and isinstance(identifier, dict)
            and identifier.get('type') == 'item-add-slot')


def arrange_graphs(content, layout, rows, columns, page, split_columns=2,
                   split_counts=None, edit_mode=True):
    """
    Lay out a tab's graphs and show at most twelve of them per page.

    Non-graph elements (headings and the filter row) stay above the graphs on the
    first page; the + slot stays below them so a new chart can always be added.
    Created charts are wrappers around a figure, so they count as graphs too.
    """
    node = content
    while isinstance(node, html.Div) and isinstance(node.children, html.Div):
        node = node.children
    items = node.children if isinstance(node.children, (list, tuple)) else [node]
    headings = [item for item in items
                if not _is_graph_item(item) and not _is_add_slot(item)]
    add_slots = [item for item in items if _is_add_slot(item)]
    graphs = [item for item in items if _is_graph_item(item)]

    try:
        rows_n = min(MAX_GRAPHS_PER_PAGE, max(1, int(rows or 1)))
        columns_n = min(MAX_GRAPHS_PER_PAGE, max(1, int(columns or 1)))
        page_n = max(1, int(page or 1))
    except (TypeError, ValueError):
        rows_n, columns_n, page_n = 1, 1, 1

    if layout == 'one':
        # One means one full-width chart per row, not one chart per invisible
        # page. The pager control is hidden, so paginating here would make every
        # chart after the first inaccessible.
        page_size, columns_n = MAX_GRAPHS_PER_PAGE, 1
    elif layout == 'vertical':
        page_size, columns_n = rows_n, 1
    elif layout == 'horizontal':
        page_size, rows_n = columns_n, 1
    elif layout == 'split':
        try:
            split_columns_n = min(MAX_GRAPHS_PER_PAGE, max(1, int(split_columns or 1)))
            counts = [min(MAX_GRAPHS_PER_PAGE, max(0, int(value or 0)))
                      for value in (split_counts or [])[:split_columns_n]]
        except (TypeError, ValueError):
            split_columns_n, counts = 2, [2, 2]
        counts.extend([0] * (split_columns_n - len(counts)))
        if sum(counts) == 0:
            counts[0] = 1
        page_size = min(MAX_GRAPHS_PER_PAGE, sum(counts))
        columns_n = split_columns_n
    else:
        page_size = min(MAX_GRAPHS_PER_PAGE, rows_n * columns_n)

    start = (page_n - 1) * page_size
    shown = graphs[start:start + page_size]
    if not shown:
        shown = graphs[:page_size]
        start = 0

    grid = {
        'display': 'grid',
        'gridTemplateColumns': f'repeat({columns_n}, minmax(0, 1fr))',
        'gap': '12px',
    }
    children = list(headings) if page_n == 1 else []
    for item in children:
        if isinstance(item, str):
            continue
        # Dash components have no `style` attribute at all until one is set,
        # so the title (a plain H3) must be given one here to span the grid.
        item.style = dict(getattr(item, 'style', None) or {},
                          gridColumn='1 / -1')
    if layout == 'split':
        # Each column gets its configured number of graphs, in order.
        offset = 0
        column_style = {'display': 'flex', 'flexDirection': 'column',
                        'gap': '12px', 'minWidth': 0}
        for count in counts:
            children.append(html.Div(shown[offset:offset + count],
                                     style=column_style))
            offset += count
    else:
        children.extend(shown)
    if layout != 'split':
        grid['gridAutoFlow'] = 'row'
        grid['gridTemplateRows'] = 'auto auto'

    if add_slots:
        # Empty layouts expose one + per visible cell. Once charts exist, only
        # show available cells: a full vertical layout with all rows occupied
        # gets no extra + until the user changes the layout or removes a chart.
        import copy
        template = add_slots[-1]
        raw_target = str((getattr(template, 'id', None) or {}).get('index', ''))
        # The one-visualisation layout has no empty cell once a chart occupies
        # it. Other layouts can still expose vacant cells for additional charts.
        slot_count = (1 if layout == 'one' and not graphs else
                      0 if layout == 'one' else
                      page_size if not graphs else max(0, page_size - len(shown)))
        copies = []
        for index in range(slot_count):
            button = copy.deepcopy(template)
            button.n_clicks = 0
            position = start + len(shown) + index
            button.id = {'type': 'item-add-slot',
                         'index': f"{raw_target}|{position}" if slot_count > 1
                         else raw_target}
            style = dict(button.style or {})
            if not edit_mode:
                # Empty pages stay blank in view mode; expose the slot only
                # when edit mode is enabled.
                style['display'] = 'none'
            if not graphs or (columns_n == 1 and slot_count == 1):
                # A new page, or a single-column layout, gets a full-cell
                # affordance instead of the small in-grid button.
                style.update({'width': '100%', 'height': '180px',
                              'fontSize': '40px'})
            button.style = style
            copies.append(button)
        children.extend(copies)
    if not graphs:
        # An empty page has no "x of y" line to show.
        return html.Div(children, style=grid)
    info = html.Span(
        f"{start + 1}-{start + len(shown)} of {len(graphs)}",
        style={'gridColumn': '1 / -1', 'fontFamily': INTER_FONT,
               'fontSize': 12, 'color': TEXT_SECONDARY})
    return html.Div([info] + children, style=grid)


def dashboard_tab_label(label, icon_path):
    """The label of a dashboard tab: an icon beside a hideable name."""
    return html.Span([
        html.Img(src=tab_icon(icon_path),
                 style={'height': '16px', 'width': '16px', 'marginRight': '8px'}),
        html.Span(label, className='tab-name'),
    ], style={'display': 'inline-flex', 'alignItems': 'center'})


def visual_kind_options():
    """Grouped choices of the + popup: generic charts and filters."""
    return [
        {
            'label': I18n.t('visual.group.generic'),
            'options': [{'label': name, 'value': name} for name in CHART_TYPES],
        },
        {
            'label': I18n.t('visual.group.filters'),
            'options': [
                {'label': I18n.t('visual.mode.multi'), 'value': 'filter-multi'},
                {'label': I18n.t('visual.mode.single'), 'value': 'filter-single'},
            ],
        },
    ]


def edit_floater_create_panel():
    """Separate chart and filter forms, sharing stores and save controls."""
    return html.Div(
        id='edit-floater-create', style={'display': 'none'},
        children=[
            html.H3(I18n.t('visual.open'), id='item-modal-title',
                    style={'marginTop': 0}),
            html.Div(id='item-kind-div', children=[
                dcc.Dropdown(id='item-kind', options=visual_kind_options(),
                             value='bar', clearable=False),
            ], style={'marginBottom': '10px'}),
            html.Div(id='item-column-div', children=[
                html.Span(I18n.t('visual.column'), style={'marginRight': '6px'}),
                dcc.Dropdown(id='item-column', options=[],
                             placeholder=I18n.t('visual.column.select')),
            ], style={'marginBottom': '10px'}),
            html.Div(id='item-visualisation-fields', children=[
                html.Div(id='item-game-div', children=[
                    html.Span(I18n.t('visual.game'), style={'marginRight': '6px'}),
                    dcc.Dropdown(id='item-game', options=[], clearable=False),
                ], style={'marginBottom': '10px'}),
                html.Div(id='item-value-div', children=[
                    html.Span(I18n.t('visual.y'), style={'marginRight': '6px'}),
                    dcc.Dropdown(id='item-y', options=[], style={'marginRight': '8px'}),
                    html.Button(I18n.t('visual.aggregation'), id='item-aggregation-toggle',
                                n_clicks=0,
                                style={'display': 'inline-block', 'marginLeft': '8px'}),
                    dcc.Dropdown(id='item-aggregation',
                                 options=[{'label': label, 'value': name}
                                          for name, label in AGGREGATION_LABELS.items()],
                                 value='value', clearable=False,
                                 style={'display': 'none'}),
                ], style={'display': 'none', 'marginBottom': '10px'}),
                html.Div(id='item-target-div', children=[
                    html.Span(I18n.t('visual.target'), style={'marginRight': '6px'}),
                    dcc.Dropdown(id='item-target', options=[]),
                ], style={'marginBottom': '10px'}),
                html.Div(id='item-mode-div', children=[
                    html.Span(I18n.t('visual.option'), style={'marginRight': '6px'}),
                    dcc.Dropdown(id='item-mode', options=[], clearable=False),
                ], style={'marginBottom': '10px'}),
                dcc.Dropdown(id='item-chart-type', options=[
                    {'label': name, 'value': name} for name in CHART_TYPES
                ], value='bar', style={'display': 'none'}),
                html.Div(id='item-labels-div', children=[
                    html.Div([
                        html.Span(I18n.t('edit.label.title'), style={'marginRight': '6px'}),
                        dcc.Input(id='item-title', type='text',
                                  placeholder=I18n.t('edit.label.title'),
                                  style={'width': '100%', 'marginBottom': '6px'}),
                    ]),
                    html.Div([
                        html.Span(I18n.t('edit.label.x'), style={'marginRight': '6px'}),
                        dcc.Input(id='item-xlabel', type='text',
                                  placeholder=I18n.t('edit.label.x'),
                                  style={'width': '100%', 'marginBottom': '6px'}),
                    ]),
                    html.Div([
                        html.Span(I18n.t('edit.label.y'), style={'marginRight': '6px'}),
                        dcc.Input(id='item-ylabel', type='text',
                                  placeholder=I18n.t('edit.label.y'),
                                  style={'width': '100%', 'marginBottom': '6px'}),
                    ]),
                ], style={'display': 'none', 'marginBottom': '10px'}),
            ]),
            html.Div(id='item-filter-fields', children=[
                html.Div(id='item-filter-fields-div', children=[
                    html.Div([
                        html.Span(I18n.t('filter.name'), style={'marginRight': '6px'}),
                        dcc.Input(id='item-filter-name', type='text',
                                  placeholder=I18n.t('filter.name'),
                                  style={'width': '100%', 'marginBottom': '6px'}),
                    ]),
                    html.Div([
                        html.Span(I18n.t('filter.target_tab'), style={'marginRight': '6px'}),
                        dcc.Dropdown(id='item-filter-target-tab', options=[],
                                     multi=True, clearable=False),
                    ], style={'marginBottom': '6px'}),
                    html.Div(id='item-filter-hidden-div', children=[
                        dcc.Checklist(
                            id='item-filter-hidden',
                            options=[{'label': I18n.t('filter.hidden'), 'value': 'hidden'}],
                            value=[], style={'marginBottom': '6px'}),
                    ], style={'display': 'none', 'marginBottom': '6px'}),
                    html.Div(id='item-filter-values-div', children=[
                        html.Span(I18n.t('filter.values'), style={'marginRight': '6px'}),
                        dcc.Dropdown(id='item-filter-values', options=[], multi=True),
                    ], style={'display': 'none', 'marginBottom': '10px'}),
                ], style={'display': 'none', 'marginBottom': '10px'}),
            ]),
            html.Div(id='item-preview', children=[],
                     style={'maxHeight': '380px', 'overflowY': 'auto'}),
            html.Div([
                html.Button(I18n.t('visual.add'), id='item-add', n_clicks=0,
                            style={'marginRight': '8px'}),
                html.Button(I18n.t('visual.cancel'), id='item-cancel', n_clicks=0),
                html.Span(id='item-status', children='',
                          style={'marginLeft': '10px', 'color': '#555'}),
            ]),
        ],
    )


PAGE_ICON_OPTIONS = [
    ('M12 5v14M5 12h14', 'page.icon.document'),
    ('M12 2L2 7l10 5 10-5-10-5z', 'page.icon.chart'),
    ('M2 12h20l-5-5-5-5-5 5-5 5z', 'page.icon.bar_chart'),
    ('M12 2L2 12l10 10 10-10z', 'page.icon.pie_chart'),
    ('M2 3h20v14H2z', 'page.icon.table'),
    ('M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z', 'page.icon.chart_circle'),
    ('M14 2H6c-1.1 0-1.99.9-1.99 2L4 14c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm0-3h-3V6h2V5H8V3H6v6H2v2h18V8H6z', 'page.icon.dashboard'),
    ('M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zm-1 16H6v-2h12v2zm0-4H6V8l6 4 6-4v6z', 'page.icon.board'),
    ('M5 5h14v3H5zM5 9h14v5H5zM5 16h14v3H5z', 'page.icon.layers'),
]


def edit_floater_pages_panel():
    """Page title and layout together, used on create and on Edit page.

    The page name (title), icon and the graph layout are one panel: a new page is
    created with the same controls used to rename and rearrange an existing one
    (ADR 0024).
    """
    label_style = {'fontSize': 12, 'marginRight': '4px'}
    return html.Div(
        id='edit-floater-pages', style={'display': 'none'},
        children=[
            html.H3(I18n.t('page.new'), id='edit-floater-page-title',
                   style={'marginTop': 0}),
            html.Div([
                html.Span(I18n.t('page.name'), style={'marginRight': '6px'}),
                dcc.Input(id='page-name-input', type='text',
                          placeholder=I18n.t('page.name'),
                          style={'width': '200px', 'marginRight': '6px'}),
                html.Span(I18n.t('page.icon'), style={'marginRight': '6px'}),
                html.Div([
                    html.Button(
                        html.Img(src=tab_icon(path), alt=I18n.t(label_key),
                                 title=I18n.t(label_key),
                                 style={'width': '22px', 'height': '22px'}),
                        id={'type': 'page-icon-option', 'index': path},
                        n_clicks=0,
                        style={'border': '2px solid #ccc', 'borderRadius': '5px',
                               'background': '#fff', 'padding': '7px',
                               'margin': '2px', 'cursor': 'pointer'})
                    for path, label_key in PAGE_ICON_OPTIONS
                ], id='page-icon-options',
                   style={'display': 'inline-flex', 'flexWrap': 'wrap',
                          'maxWidth': '250px', 'verticalAlign': 'middle'}),
                dcc.Store(id='page-icon-input', data=DEFAULT_TAB_ICON_PATH),
                html.Button(I18n.t('page.add'), id='page-add', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('page.edit'), id='page-rename', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('page.delete'),
                            id={'type': 'page-delete', 'index': 'current'},
                            n_clicks=0),
            ], style={'marginBottom': '12px',
                      'borderBottom': f'1px solid {BRAND_SOFT}',
                      'paddingBottom': '10px'}),
            html.Div(id='edit-floater-layout-section', children=[
                html.H3(I18n.t('page.layout.choose'), id='page-layout-title',
                        style={'marginTop': 0}),
                html.Div([
                    html.Span(I18n.t('graphs.layout'), style={
                        **label_style, 'display': 'block', 'marginBottom': '8px'}),
                    html.Div([
                        html.Button([
                            html.Span(I18n.t(key), style={'marginBottom': '6px'}),
                            layout_preview(value),
                        ], id={'type': 'layout-choice', 'index': value},
                           n_clicks=0,
                           style={'border': '2px solid #ccc', 'borderRadius': '6px',
                                  'background': LIGHT_CARD, 'color': '#1e1e1e',
                                  'padding': '8px', 'cursor': 'pointer',
                                  'minWidth': '76px', 'display': 'flex',
                                  'flexDirection': 'column', 'alignItems': 'center',
                                  'fontSize': '12px'})
                        for value, key in GRAPH_LAYOUT_OPTIONS
                    ], style={'display': 'flex', 'flexWrap': 'wrap', 'gap': '8px',
                              'marginBottom': '12px'}),
                    dcc.Dropdown(
                        id='graph-layout', value='one', clearable=False,
                        options=[{'label': I18n.t(key), 'value': value}
                                 for value, key in GRAPH_LAYOUT_OPTIONS],
                        style={'display': 'none'}),
                    html.Div([
                        html.Span(I18n.t('graphs.rows'), style=label_style),
                        dcc.Input(id='graph-vertical-count', type='number', min=1,
                                  max=MAX_GRAPHS_PER_PAGE, value=3,
                                  style={'width': '60px'}),
                    ], id='vertical-count-control', style={'display': 'none'}),
                    html.Div([
                        html.Span(I18n.t('graphs.columns'), style=label_style),
                        dcc.Input(id='graph-horizontal-count', type='number', min=1,
                                  max=MAX_GRAPHS_PER_PAGE, value=2,
                                  style={'width': '60px'}),
                    ], id='horizontal-count-control', style={'display': 'none'}),
                    html.Div([
                        html.Span(I18n.t('graphs.rows'), style=label_style),
                        dcc.Input(id='graph-rows', type='number', min=1,
                                  max=MAX_GRAPHS_PER_PAGE, value=3,
                                  style={'width': '60px', 'marginRight': '10px'}),
                        html.Span(I18n.t('graphs.columns'), style=label_style),
                        dcc.Input(id='graph-columns', type='number', min=1,
                                  max=MAX_GRAPHS_PER_PAGE, value=2,
                                  style={'width': '60px'}),
                    ], id='grid-dimensions-control', style={'display': 'none'}),
                    html.Div([
                        html.Span(I18n.t('graphs.columns'), style=label_style),
                        dcc.Input(id='graph-split-columns', type='number', min=1,
                                  max=MAX_GRAPHS_PER_PAGE, value=2,
                                  style={'width': '60px'}),
                        html.Div([
                            html.Div([
                                html.Span(f"{I18n.t('graphs.columns')} {index + 1}: ",
                                          style={'fontSize': 12, 'marginRight': '4px'}),
                                dcc.Input(id={'type': 'graph-split-count', 'index': index},
                                          type='number', min=0,
                                          max=MAX_GRAPHS_PER_PAGE, value=2,
                                          style={'width': '60px'}),
                            ], id={'type': 'split-column-control', 'index': index},
                               style={'display': 'inline-block', 'margin': '4px'})
                            for index in range(MAX_GRAPHS_PER_PAGE)
                        ], id='graph-split-counts'),
                    ], id='split-dimensions-control', style={'display': 'none'}),
                    dcc.Input(id='graph-page', type='number', min=1, value=1,
                              style={'display': 'none'}),
                    dcc.Store(id='graph-split-counts-data', data=[2, 2]),
                ]),
            ]),
        ],
    )


def edit_floater_config_panel():
    """The Get/load/export configuration panel of the floater (ADR 0024)."""
    return html.Div(
        id='edit-floater-config', style={'display': 'none'},
        children=[
            html.H3(I18n.t('edit.config'), style={'marginTop': 0}),
            html.Div([
                dcc.Input(id='config-name-input', type='text',
                          placeholder=I18n.t('config.name'),
                          style={'width': '180px', 'marginRight': '6px'}),
                html.Button(I18n.t('config.save'), id='config-save', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('config.load'), id='config-load', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('config.delete'), id='config-delete', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('config.refresh'), id='config-refresh', n_clicks=0,
                            style={'marginRight': '4px'}),
                html.Button(I18n.t('config.export'), id='config-export', n_clicks=0,
                            style={'marginRight': '4px'}),
                dcc.Dropdown(id='config-saved-dropdown', options=[], value=None,
                             placeholder=I18n.t('config.load'),
                             style={'width': '200px', 'display': 'inline-block',
                                    'verticalAlign': 'middle', 'marginRight': '6px'}),
                dcc.Upload(id='config-import', children=I18n.t('config.import'),
                           accept='.json,application/json',
                           style={'display': 'inline-block', 'padding': '5px 10px',
                                  'border': f'1px solid {BRAND_PRIMARY}',
                                  'borderRadius': '4px', 'cursor': 'pointer'}),
                html.Span(id='config-status', children='',
                          style={'marginLeft': '10px', 'color': '#555'}),
                html.Hr(style={'margin': '12px 0 8px'}),
                html.H4(I18n.t('dashboard.history'), style={'margin': '0 0 6px'}),
                html.Div([
                    dcc.Dropdown(
                        id='dashboard-history-dropdown', options=[], value=None,
                        placeholder=I18n.t('dashboard.history_select'),
                        style={'width': '260px', 'display': 'inline-block',
                               'marginRight': '6px'}),
                    html.Button(I18n.t('dashboard.history_refresh'),
                                id='dashboard-history-refresh', n_clicks=0,
                                style={'marginRight': '6px'}),
                    html.Button(I18n.t('dashboard.history_revert'),
                                id='dashboard-history-revert', n_clicks=0),
                ]),
                html.Span(id='dashboard-history-status', children='',
                          style={'display': 'block', 'marginTop': '6px',
                                 'color': '#555'}),
            ]),
        ],
    )


def _dashboard_history_options(identity):
    """History choices for one dashboard identity, newest first."""
    if not identity:
        return []
    simlet_id, session_id, dashboard_id = identity
    revisions = list_dashboard_history(dashboard_id, simlet_id, session_id)
    return [{'label': revision, 'value': revision} for revision in revisions]


def _dashboard_path_from_locations(internal_path, outer_path):
    """Prefer the outer SIMVA URL when the nested route is only internal."""
    for path in (outer_path, internal_path):
        if not path:
            continue
        try:
            identity = dashboard_context(path)
        except (TypeError, ValueError):
            continue
        if identity is not None:
            return path, identity
    return None, None


@callback(
    [
        Output('dashboard-history-dropdown', 'options', allow_duplicate=True),
        Output('dashboard-history-dropdown', 'value', allow_duplicate=True),
    ],
    [
        Input('dashboard-history-refresh', 'n_clicks'),
        Input('edit-floater-mode', 'data'),
    ],
    [
        State('url-t-mon', 'pathname'),
        State('url', 'pathname'),
        State('dashboard-history-dropdown', 'value'),
    ],
    prevent_initial_call=True,
)
def update_dashboard_history(refresh_n, mode, internal_path, outer_path, selected):
    """List revisions belonging to the dashboard currently open."""
    triggered = (dash.callback_context.triggered or [{}])[0].get('prop_id', '')
    if 'dashboard-history-refresh' not in triggered and mode != 'config':
        raise PreventUpdate
    _, identity = _dashboard_path_from_locations(internal_path, outer_path)
    if identity is None:
        return [], None
    options = _dashboard_history_options(identity)
    values = {option['value'] for option in options}
    return options, (selected if selected in values else None)


@callback(
    [
        Output('config-command', 'data', allow_duplicate=True),
        Output('dashboard-history-status', 'children'),
        Output('dashboard-history-dropdown', 'options', allow_duplicate=True),
        Output('dashboard-history-dropdown', 'value', allow_duplicate=True),
    ],
    Input('dashboard-history-revert', 'n_clicks'),
    [
        State('dashboard-history-dropdown', 'value'),
        State('url-t-mon', 'pathname'),
        State('url', 'pathname'),
    ],
    prevent_initial_call=True,
)
def revert_dashboard_revision(revert_n, selected, internal_path, outer_path):
    """Restore one revision and make the restored state visible immediately."""
    if not int(revert_n or 0) > 0:
        raise PreventUpdate
    _, identity = _dashboard_path_from_locations(internal_path, outer_path)
    if identity is None:
        return (no_update, I18n.t('dashboard.history_error'), no_update,
                no_update)
    if not selected:
        return (no_update, I18n.t('dashboard.history_select'), no_update,
                no_update)
    simlet_id, session_id, dashboard_id = identity
    try:
        parsed = revert_dashboard(dashboard_id, simlet_id, session_id, selected)
    except (OSError, TypeError, ValueError) as error:
        return (no_update,
                f"{I18n.t('dashboard.history_error')}: {error}",
                no_update, no_update)
    command = {
        'action': 'replace',
        'config': parsed,
        # A revert is already persisted by the storage layer. Applying it to
        # the in-memory dashboard must not create a second revision.
        'persist': False,
        'nonce': uuid.uuid4().hex,
    }
    options = _dashboard_history_options(identity)
    return command, I18n.t('dashboard.history_reverted'), options, None


def edit_floater_layout():
    """The simva-front floating window: backdrop, centred card and × close.

    The DOM mirrors `partials/iframe.ejs` and the `.iframe_floating` rules of
    simva-front: a fixed full-viewport container, a `.backdrop`, a `.floater`
    card (width `calc(100vw - 32px)`, white, rounded, scrollable), the close
    button in its top-right corner, and the form content with a 48px top
    padding. Styles are inline because a deployed proxy may not serve
    `/assets/...` (ADR 0011); the class names keep the structure recognisable
    (ADR 0024).
    """
    return html.Div(
        id='edit-floater',
        className='iframe_floating new_element floating',
        style={'display': 'none', 'position': 'fixed', 'inset': 0,
               'zIndex': 9999, 'justifyContent': 'center',
               'alignItems': 'center'},
        children=[
            # .backdrop
            html.Div(className='backdrop', style={
                'position': 'fixed', 'inset': 0,
                'background': 'rgba(0,0,0,0.5)', 'zIndex': 0,
            }),
            # .floater
            html.Div(
                id='edit-floater-card', className='floater',
                style={'position': 'relative', 'zIndex': 1,
                       'width': 'calc(100vw - 32px)',
                       'display': 'flex', 'flexDirection': 'column',
                       'background': '#fff', 'borderRadius': '8px',
                       'overflow': 'hidden', 'height': 'auto',
                       'maxHeight': 'calc(100vh - 32px)'},
                children=[
                    # .iframe_floating_close — top-right of the card
                    html.Button(
                        '×', id='edit-floater-close', n_clicks=0,
                        className='iframe_floating_close',
                        **{'aria-label': 'Close'},
                        style={'position': 'absolute', 'top': '8px',
                               'right': '8px', 'zIndex': 10,
                               'fontSize': '1.4rem', 'lineHeight': 1,
                               'width': '32px', 'height': '32px',
                               'display': 'flex', 'alignItems': 'center',
                               'justifyContent': 'center', 'border': 'none',
                               'borderRadius': '4px', 'background': 'none',
                               'cursor': 'pointer', 'color': '#666'},
                    ),
                    # .iframe_content — where simva-front injects its forms
                    html.Div(
                        id='edit-floater-body', className='iframe_content',
                        style={'display': 'flex', 'flexDirection': 'column',
                               'flex': '1 1 auto', 'minHeight': 0,
                               'overflow': 'auto',
                               'padding': '48px 20px 20px 20px'},
                        children=[
                            edit_floater_create_panel(),
                            edit_floater_pages_panel(),
                            edit_floater_config_panel(),
                        ],
                    ),
                ],
            ),
        ],
    )


@callback(
    [Output('item-modal-title', 'children'),
     Output('item-add', 'children')],
    [Input('item-edit-index', 'data'), Input('item-kind', 'value')],
)
def update_item_modal_title(edit_index, kind):
    """Label the floater and submit action for the chart/filter action."""
    editing = isinstance(edit_index, dict) and bool(edit_index.get('index'))
    is_filter = (str((edit_index or {}).get('index') or '').startswith('filter:')
                 or kind in ('filter-multi', 'filter-single'))
    if is_filter:
        label = I18n.t('edit.filter' if editing else 'filter.add')
    else:
        label = I18n.t('edit.visualisation' if editing else 'visual.add_visualisation')
    return label, label


@callback(
    Output('item-kind', 'options'),
    [Input('item-edit-index', 'data'), Input('floater-item-kind', 'data')],
)
def update_item_kind_options(edit_index, floater_kind):
    """Keep chart and filter forms separate while preserving filter mode choice."""
    index = str((edit_index or {}).get('index') or '')
    is_filter = index.startswith('filter:') or floater_kind in (
        'filter-multi', 'filter-single')
    if is_filter:
        return [
            {'label': I18n.t('visual.mode.multi'), 'value': 'filter-multi'},
            {'label': I18n.t('visual.mode.single'), 'value': 'filter-single'},
        ]
    if index or floater_kind in ('bar', 'visualisation'):
        return [{'label': name, 'value': name} for name in CHART_TYPES]
    return visual_kind_options()


def config_confirm_layout():
    """The Replace / Append / Cancel choice shown before an import is applied."""
    return html.Div(
        id='config-confirm-modal',
        style={'display': 'none', 'position': 'fixed', 'top': '25%',
               'left': '35%', 'width': '30%', 'background': LIGHT_CARD,
               'border': f'2px solid {BRAND_PRIMARY}', 'borderRadius': '8px',
               'padding': '20px', 'zIndex': 2000},
        children=[
            html.H3(I18n.t('config.confirm'), style={'marginTop': 0}),
            html.Button(I18n.t('config.replace'), id='config-confirm-replace',
                        n_clicks=0, style={'marginRight': '8px'}),
            html.Button(I18n.t('config.append'), id='config-confirm-append',
                        n_clicks=0, style={'marginRight': '8px'}),
            html.Button(I18n.t('visual.cancel'), id='config-confirm-cancel', n_clicks=0),
        ],
    )


def tab_remove_confirm_layout():
    """The confirmation shown before a named tab with content is removed."""
    return html.Div(
        id='tab-remove-confirm-modal',
        style={'display': 'none', 'position': 'fixed', 'top': '30%',
               'left': '35%', 'width': '30%', 'background': LIGHT_CARD,
               'border': f'2px solid {BRAND_PRIMARY}', 'borderRadius': '8px',
               'padding': '20px', 'zIndex': 2000},
        children=[
            html.H3(I18n.t('edit.remove_tab'), style={'marginTop': 0}),
            html.P(I18n.t('edit.confirm_tab')),
            html.Button(I18n.t('edit.remove'), id='tab-remove-confirm',
                        n_clicks=0, style={'marginRight': '8px'}),
            html.Button(I18n.t('visual.cancel'), id='tab-remove-cancel', n_clicks=0),
        ],
    )


# Floater for creating a new named dashboard (ADR 0025).
def dashboard_create_modal_layout():
    return html.Div(
        html.Div([
            html.H3(I18n.t('dashboard.new'), style={'fontFamily': INTER_FONT}),
            dcc.Input(id='dashboard-create-name', type='text',
                      placeholder=I18n.t('dashboard.name'),
                      style={'width': '100%', 'margin': '8px 0'}),
            html.Div([
                html.Button(I18n.t('dashboard.create'),
                            id='dashboard-create-submit', n_clicks=0,
                            style={'marginRight': '8px'}),
                html.Button(I18n.t('visual.cancel'),
                            id='dashboard-create-cancel', n_clicks=0),
            ], style={'marginTop': '8px'}),
            html.Span(id='dashboard-create-status', children='',
                      style={'display': 'block', 'marginTop': '8px',
                             'color': '#a33', 'fontSize': '0.9em'}),
        ], style={'backgroundColor': '#fff', 'padding': '16px',
                 'borderRadius': '8px', 'width': '320px'}),
        id='dashboard-create-modal',
        style={'display': 'none', 'position': 'fixed', 'inset': 0,
               'zIndex': 10000, 'justifyContent': 'center',
               'alignItems': 'center', 'backgroundColor': 'rgba(0,0,0,0.4)'},
    )


TMonBody=html.Div([
    dcc.Location(id='url-t-mon', refresh=False), # Location component for URL handling
    dcc.Location(id='dashboard-redirect', refresh=True),
    dcc.Store(id='dashboard-create-context', data={}),
    # Written only when the header language changes; the reload picks up lng.
    dcc.Location(id='i18n-location', refresh=True),
    # Standalone simva-front-style overlay at the app level: it lives outside
    # output-t-mon so it is above the whole page, not only the dashboard.
    edit_floater_layout(),
    dashboard_create_modal_layout(),
    html.Div(id='output-t-mon', style={'display': 'none'}, children=[
        dcc.Store(id='activity-filter-hidden', data=[]),
        dcc.Store(id='created-charts', data=[]),
        dcc.Store(id='chart-position-drop', data=None),
        # Edit mode and the item/tab being changed. They are transient UI state:
        # only the mutations they enable are saved in an ADR 0015 configuration.
        dcc.Store(id='edit-mode', data=False),
        dcc.Store(id='item-edit-index', data=None),
        dcc.Store(id='tab-remove-pending', data=None),
        # An administrator's overrides of the graphs in the default definition,
        # keyed by tab:page:graph. The deployed JSON file is never modified.
        dcc.Store(id='default-graph-overrides', data={}),
        # Named pages and the filters of the open page. The stores have one
        # writer (update_page_state) and many readers, so a chart and the row
        # of filters above it always describe the same view.
        dcc.Store(id='dashboard-pages', data=[]),
        dcc.Store(id='page-filters', data=[]),
        # Selected values of the filters declared by the default dashboard. The
        # definition supplies their labels and columns; this store only holds
        # what the user has chosen in the row above a page's graphs.
        dcc.Store(id='definition-filters',
                  data=(DefaultDashboard.initial_filter_values(DASHBOARD_DEFINITION)
                        if DASHBOARD_DEFINITION else {})),
        # Which page the floater acts on, which of its panels is open, and the
        # last import waiting for Replace, Append or Cancel. All transient.
        dcc.Store(id='edit-floater-target', data=None),
        dcc.Store(id='edit-floater-mode', data=None),
        # Which kind the create panel starts with: filter + opens a filter,
        # every other creation entry point opens a chart.
        dcc.Store(id='floater-item-kind', data=None),
        dcc.Store(id='config-pending', data=None),
        # A loaded/imported configuration is announced here; callbacks that
        # own a tab, a hidden-activity list, a page or the layout listen to it.
        dcc.Store(id='config-command', data=None),
        dcc.Download(id='config-download'),
        # Dashboard header: where the user is, the activity selector and the
        # filters of the open page. This replaces the SIMVA browser while a
        # dashboard is open, so those controls no longer depend on the browser
        # being visible.
        html.Div(id='dashboard-header', children=[
            html.H3(id='dashboard-title',
                    style={'fontFamily': INTER_FONT, 'fontSize': 16,
                           'margin': '0 0 6px'}),
            html.Div(id='activity-filter-controls', style={'display': 'none'}, children=[
                html.Span('Activities: ', style={'marginRight': '10px'}),
                html.Button('All', id='activity-filter-all', n_clicks=0,
                            style={'marginRight': '5px'}),
                html.Button('None', id='activity-filter-none', n_clicks=0,
                            style={'marginRight': '15px'}),
                html.Span(id='activity-filter-info', children='', style={'color': '#555'}),
            ]),
            html.Div(id='activity-filter-div', children=[], style={'margin': '5px 0'}),
            # All filters of the open page — all-tabs, this-tab and page ones —
            # are drawn in the top bar, with the filter + after them in edit mode.
            html.Div(id='dashboard-filter-bar', children=[],
                     style={'display': 'flex', 'flexWrap': 'wrap',
                            'alignItems': 'center', 'gap': '8px',
                            'margin': '5px 0'}),
            html.Div([
                html.Button(I18n.t('edit.mode.enable'), id='edit-toggle', n_clicks=0),
                # Page name, icon and layout are one panel, so one button opens it
                # for both adding/renaming a page and rearranging its graphs.
                html.Button(I18n.t('edit.page'), id='edit-page-button', n_clicks=0,
                            style={'marginLeft': '6px', 'display': 'none'}),
                html.Button(I18n.t('edit.config'), id='edit-config-button', n_clicks=0,
                            style={'marginLeft': '6px', 'display': 'none'}),
                html.Span(id='dashboard-save-status', children='',
                          style={'marginLeft': '10px', 'color': '#555',
                                 'fontSize': '0.9em'}),
            ], style={'margin': '4px 0'}),
        ], style={'padding': '8px 20px', 'borderBottom': '1px solid #ddd'}),
        # The tab bar is a sidebar for the dashboard; the visualisations sit to
        # its right. The app header and footer stay outside this panel.
        html.Div([
            html.Div([
                html.Button('◀', id='dashboard-tabs-toggle', n_clicks=0,
                            title='Show icons only / show tab names',
                            style={'background': 'none', 'border': 'none',
                                   'cursor': 'pointer', 'fontSize': '16px',
                                   'padding': '6px'}),
                dcc.Tabs(
                    id='t-mon-tabs', value=None, vertical=True,
                    className='dashboard-tabs',
                    # Includes the hidden new-tab + at the end of the bar, so
                    # its callback output exists on the first render.
                    children=dashboard_tab_children([]),
                ),
            ], id='dashboard-tabs-wrapper', className='dashboard-tabs-full',
                style={'display': 'flex', 'alignItems': 'flex-start',
                       'flex': '0 0 auto'}),
            html.Div(id='dashboard-content', children=[
                # Loader/upload log, including the file name and date, belongs
                # beside the visualisations rather than above the tab bar.
                html.Div(id='content', children=[]),
                # Creation, titles, pages, layout and configuration are all in
                # the floater window; only confirmations stay inline (ADR 0024).
                config_confirm_layout(),
                tab_remove_confirm_layout(),
                html.Div(id="tabs-content"),
            ], style={'flex': '1 1 auto', 'minWidth': 0, 'padding': '10px 20px'}),
        ], style={'display': 'flex', 'alignItems': 'flex-start'}),
    ])
])
TMonFooter=html.Div([
    html.Hr(style={'margin': '0 0 8px 0'}),
    # Live updates only apply to statements read from SIMVA/LRS. Local uploads
    # have no source to poll, so this row is hidden unless the SIMVA app shows it.
    html.Div([
        dcc.Checklist(
            id='lrs-poll-enabled',
            options=[{'label': ' Live updates', 'value': 'on'}],
            value=[],
            style={'display': 'inline-block', 'marginRight': '15px'}
        ),
        dcc.Dropdown(
            id='lrs-poll-rate',
            options=[{'label': f'{s} seconds', 'value': s}
                     for s in (5, 10, 30, 60, 300)],
            value=10, clearable=False,
            style={'display': 'inline-block', 'width': '140px'}
        ),
        html.Span(id='lrs-poll-count', children='',
                  style={'marginLeft': '15px'}),
        html.Span(id='lrs-poll-status', children='',
                  style={'fontSize': '0.85em', 'color': '#555',
                         'marginLeft': '15px'}),
    ], id='live-updates-footer', style={'display': 'none', 'alignItems': 'center'}),
    html.H4(children='T-MON, by eUCM research team',
            style={'margin': '0', 'fontFamily': INTER_FONT, 'fontSize': 14}),
], style={
    # `marginTop: auto` in the page's flex column puts it at the bottom even on a
    # short page; sticky bottom keeps it in view while a long page scrolls.
    'position': 'sticky',
    'bottom': 0,
    'zIndex': 999,
    'marginTop': 'auto',
    'padding': '8px 20px',
    'backgroundColor': '#fff',
    'borderTop': '1px solid rgba(0,0,0,0.1)',
})


# The creation and confirmation popups share one style object each so no two
# callbacks write the same Output property.
_MODAL_VISIBLE = {'display': 'block'}
_MODAL_HIDDEN = {'display': 'none'}
# A Dash style callback replaces the whole style dict, so the floater's
# overlay properties must be written back on every show/hide, not just once in
# the initial layout — otherwise it drops out of fixed positioning and lands
# in the document flow at the top of the page.
_FLOATER_OVERLAY = {
    'position': 'fixed', 'inset': 0, 'zIndex': 9999,
    'justifyContent': 'center', 'alignItems': 'center',
}
_FLOATER_VISIBLE = {**_FLOATER_OVERLAY, 'display': 'flex'}
_FLOATER_HIDDEN = {**_FLOATER_OVERLAY, 'display': 'none'}


@callback(
    Output('t-mon-tabs', 'children'),
    [Input('dashboard-pages', 'data'), Input('edit-mode', 'data')],
)
def render_dashboard_tabs(pages, edit_mode):
    """Rebuild the tab bar when a named page changes or edit mode is toggled."""
    return dashboard_tab_children(pages, bool(edit_mode))


@callback(
    Output('graph-layout', 'value', allow_duplicate=True),
    Input({'type': 'layout-choice', 'index': dash.dependencies.ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def select_graph_layout(clicks):
    """Set the hidden layout value when a visual layout tile is clicked."""
    triggered = dash.callback_context.triggered
    if not triggered or not triggered[0].get('prop_id'):
        raise PreventUpdate
    if not int(triggered[0].get('value') or 0):
        raise PreventUpdate
    layout = _pattern_index(triggered[0]['prop_id'], '.n_clicks')
    if layout not in {value for value, _ in GRAPH_LAYOUT_OPTIONS}:
        raise PreventUpdate
    return layout


@callback(
    [
        Output('edit-floater-create', 'style'),
        Output('edit-floater-pages', 'style'),
        Output('edit-floater-config', 'style'),
        Output('edit-floater-page-title', 'children'),
        Output('page-add', 'style'),
        Output('page-rename', 'style'),
        Output({'type': 'page-delete', 'index': 'current'}, 'style'),
        Output({'type': 'page-icon-option', 'index': dash.dependencies.ALL}, 'style'),
        Output('page-layout-title', 'children'),
        Output({'type': 'split-column-control', 'index': dash.dependencies.ALL}, 'style'),
        Output({'type': 'layout-choice', 'index': dash.dependencies.ALL}, 'style'),
        Output('vertical-count-control', 'style'),
        Output('horizontal-count-control', 'style'),
        Output('grid-dimensions-control', 'style'),
        Output('split-dimensions-control', 'style'),
    ],
    [
        Input('edit-floater-mode', 'data'),
        Input('t-mon-tabs', 'value'),
        Input('dashboard-pages', 'data'),
        Input('graph-layout', 'value'),
        Input('graph-split-columns', 'value'),
        Input('graph-vertical-count', 'value'),
        Input('graph-horizontal-count', 'value'),
        Input({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
        Input('page-icon-input', 'data'),
    ],
    prevent_initial_call='initial_duplicate',
)
def render_edit_floater_panels(mode, tab=None, pages=None, layout='one',
                               split_columns=2, vertical_count=3,
                               horizontal_count=2, split_counts=None,
                               page_icon=DEFAULT_TAB_ICON_PATH):
    """Show the appropriate page editor controls for the new/edit context."""
    active = 'pages' if mode in ('layout', 'new-page', 'edit-page') else mode
    styles = tuple(_MODAL_VISIBLE if active == panel else _MODAL_HIDDEN
                   for panel in ('create', 'pages', 'config'))
    page = page_by_key(pages, tab) if isinstance(tab, str) else None
    try:
        triggered = dash.callback_context.triggered or []
    except dash.exceptions.MissingCallbackContextException:
        triggered = []
    layout_control_changed = any(
        entry.get('prop_id') == 'graph-layout.value' for entry in triggered)
    # Shared controls can still contain the last edited page's selection while
    # switching context. When opening Edit page, paint the saved tab layout;
    # honor the control itself only for a live layout change preview.
    page_layout = (page.get('layout') or {}) if page is not None else {}
    if mode == 'edit-page' and page is not None and not layout_control_changed:
        layout = page_layout.get('graph-layout', 'one')
        split_columns = page_layout.get('graph-split-columns', 2)
    is_new_page = mode in ('new-page', 'pages') and (mode == 'new-page' or page is None)
    title = I18n.t('page.new' if is_new_page else 'page.edit')
    layout_title = I18n.t('page.layout.choose' if is_new_page else 'page.layout.edit')
    add_style = {'display': 'inline-block' if is_new_page else 'none',
                 'marginRight': '4px'}
    edit_style = {'display': 'inline-block' if not is_new_page else 'none',
                  'marginRight': '4px'}
    delete_style = {'display': 'inline-block' if not is_new_page else 'none'}
    try:
        triggered = dash.callback_context.triggered or []
    except dash.exceptions.MissingCallbackContextException:
        triggered = []
    context_changed = any(
        entry.get('prop_id', '').startswith(('edit-floater-mode.', 't-mon-tabs.'))
        for entry in triggered)
    page_name = (page.get('name') if page is not None and mode == 'edit-page'
                 else '') if context_changed or mode in ('new-page', 'pages') else no_update
    selected_icon = (page.get('icon') or DEFAULT_TAB_ICON_PATH
                     if page is not None and mode == 'edit-page'
                     else page_icon or DEFAULT_TAB_ICON_PATH)
    icon_styles = [
        {'border': f"2px solid {BRAND_PRIMARY if path == selected_icon else '#ccc'}",
         'borderRadius': '5px', 'background': '#fff', 'padding': '7px',
         'margin': '2px', 'cursor': 'pointer'}
        for path, _ in PAGE_ICON_OPTIONS]
    try:
        columns_count = min(MAX_GRAPHS_PER_PAGE, max(1, int(split_columns or 1)))
    except (TypeError, ValueError):
        columns_count = 1
    split_styles = [
        {'display': 'inline-block' if index < columns_count else 'none',
         'margin': '4px'}
        for index in range(MAX_GRAPHS_PER_PAGE)]
    layout_styles = [
        {'border': f"2px solid {BRAND_PRIMARY if value == layout else '#ccc'}",
         'borderRadius': '6px', 'background': LIGHT_CARD,
         'color': '#1e1e1e', 'padding': '8px', 'cursor': 'pointer',
         'minWidth': '76px', 'display': 'flex', 'flexDirection': 'column',
         'alignItems': 'center', 'fontSize': '12px'}
        for value, _ in GRAPH_LAYOUT_OPTIONS]
    visibility = (
        {'display': 'block' if layout == 'vertical' else 'none'},
        {'display': 'block' if layout == 'horizontal' else 'none'},
        {'display': 'block' if layout == 'grid' else 'none'},
        {'display': 'block' if layout == 'split' else 'none'},
    )
    return (*styles, title, add_style, edit_style, delete_style,
            icon_styles, layout_title, split_styles,
            layout_styles, *visibility)


@callback(
    Output('page-name-input', 'value'),
    [Input('edit-floater-mode', 'data'), Input('t-mon-tabs', 'value')],
    State('dashboard-pages', 'data'),
    prevent_initial_call=True,
)
def prefill_page_name(mode, tab, pages):
    """Prefill the name only when opening or changing the page editor context."""
    if mode == 'edit-page':
        page = page_by_key(pages, tab) if isinstance(tab, str) else None
        return page.get('name', '') if page is not None else ''
    if mode == 'new-page':
        return ''
    return no_update


@callback(
    [Output('page-icon-input', 'data'),
     Output('dashboard-pages', 'data', allow_duplicate=True)],
    Input({'type': 'page-icon-option', 'index': dash.dependencies.ALL}, 'n_clicks'),
    State('edit-floater-mode', 'data'),
    State('dashboard-pages', 'data'),
    State('t-mon-tabs', 'value'),
    prevent_initial_call=True,
)
def select_page_icon(clicks, mode, pages, tab):
    """Store the icon chosen by clicking one of the visible icon buttons."""
    triggered = dash.callback_context.triggered
    if not triggered or not triggered[0].get('prop_id'):
        raise PreventUpdate
    if not int(triggered[0].get('value') or 0):
        raise PreventUpdate
    icon = _pattern_index(triggered[0]['prop_id'], '.n_clicks')
    if icon not in {path for path, _ in PAGE_ICON_OPTIONS}:
        raise PreventUpdate
    if mode == 'edit-page':
        updated = [dict(item) for item in pages or []]
        page = page_by_key(updated, tab) if isinstance(tab, str) else None
        if page is not None:
            next(page_item for page_item in updated
                 if str(page_item.get('id')) == str(page.get('id')))['icon'] = icon
            return icon, updated
    return icon, no_update


@callback(
    Output('dashboard-save-status', 'children', allow_duplicate=True),
    Input('page-icon-input', 'data'),
    [
        State('edit-floater-mode', 'data'),
        State('dashboard-pages', 'data'),
        State('t-mon-tabs', 'value'),
        State('url', 'pathname'),
    ],
    prevent_initial_call=True,
)
def persist_page_icon(icon, mode, pages, tab, pathname):
    """Persist an icon-only edit of an existing page."""
    if mode != 'edit-page':
        raise PreventUpdate
    page = page_by_key(pages, tab) if isinstance(tab, str) else None
    if page is None:
        raise PreventUpdate
    try:
        identity = dashboard_context(pathname)
        if identity is None:
            raise PreventUpdate
        simlet_id, session_id, dashboard_id = identity
        document = (load_dashboard(dashboard_id, simlet_id, session_id)
                    or build_document())
        document['tabs'] = [dict(item) for item in (pages or [])
                            if isinstance(item, dict)]
        document['active_tab'] = tab
        save_dashboard(dashboard_id, document, simlet_id, session_id)
    except (OSError, TypeError, ValueError) as error:
        return f"{I18n.t('dashboard.save_error')}: {error}"
    return I18n.t('dashboard.saved')


@callback(
    [
        Output('tab-remove-pending', 'data'),
        Output('tab-remove-confirm-modal', 'style'),
    ],
    [
        Input({'type': 'tab-remove', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input('tab-remove-confirm', 'n_clicks'),
        Input('tab-remove-cancel', 'n_clicks'),
    ],
    [State('tab-remove-pending', 'data')],
)
def handle_tab_remove_request(remove_clicks, confirm_n, cancel_n, pending):
    """Ask before removing a tab; the single writer applies a confirmed removal."""
    triggered = dash.callback_context.triggered
    prop_id = triggered[0]['prop_id'] if triggered else ''
    if prop_id.startswith('{') and 'tab-remove' in prop_id and any(remove_clicks or []):
        return str(_pattern_index(prop_id, '.n_clicks') or ''), _MODAL_VISIBLE
    if 'tab-remove-confirm' in prop_id or 'tab-remove-cancel' in prop_id:
        return None, _MODAL_HIDDEN
    raise PreventUpdate


@callback(
    Output('definition-filters', 'data'),
    Input({'type': 'definition-filter', 'index': dash.dependencies.ALL}, 'value'),
    State('definition-filters', 'data'),
)
def update_definition_filter_values(values, current):
    """Remember the choice made in one of the dashboard definition's filters."""
    triggered = dash.callback_context.triggered
    if not triggered or not triggered[0].get('prop_id'):
        raise PreventUpdate
    identifier = _pattern_index(triggered[0]['prop_id'], '.value')
    if identifier is None:
        raise PreventUpdate
    value = triggered[0].get('value')
    selected = list(value) if isinstance(value, (list, tuple)) else (
        [value] if value else [])
    updated = dict(current if isinstance(current, dict) else {})
    updated[str(identifier)] = selected
    return updated


@callback(
    [
        # One state machine owns edit mode and the floater, so no two callbacks
        # write the same output (ADR 0024).
        Output('edit-mode', 'data'),
        Output('edit-toggle', 'children'),
        Output('edit-page-button', 'style'),
        Output('edit-config-button', 'style'),
        Output(NEW_TAB_ADD_ID, 'style'),
        Output('edit-floater', 'style'),
        Output('edit-floater-mode', 'data'),
        Output('edit-floater-target', 'data'),
        Output('item-edit-index', 'data'),
        Output('floater-item-kind', 'data'),
    ],
    [
        Input('edit-toggle', 'n_clicks'),
        Input('edit-floater-close', 'n_clicks'),
        Input('edit-page-button', 'n_clicks'),
        Input('edit-config-button', 'n_clicks'),
        Input({'type': 'item-add-slot', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input({'type': 'filter-add-slot', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input('item-cancel', 'n_clicks'),
        Input('item-add', 'n_clicks'),
        Input({'type': 'item-edit', 'index': dash.dependencies.ALL}, 'n_clicks'),
        Input({'type': 'default-graph-edit', 'index': dash.dependencies.ALL},
              'n_clicks'),
        Input(NEW_TAB_ADD_ID, 'n_clicks'),
        Input('t-mon-tabs', 'value'),
        Input('page-add', 'n_clicks'),
    ],
    [State('edit-mode', 'data')],
)
def toggle_edit_floater(edit_n, close_n, page_n, config_n,
                        slot_clicks, filter_clicks, cancel_n, add_n, edit_clicks,
                        default_edit_clicks, new_tab_n, tab, page_add_n, enabled):
    """Edit mode and the floater are controlled separately here.

    The Edit button only toggles edit mode. The section buttons open their
    panels; a + slot or an item's Edit opens creation, and the top bar's filter
    + opens the same create panel with a filter preselected. The floater's ×
    and the panel's Cancel only close the window (ADR 0024).
    """
    triggered = dash.callback_context.triggered
    prop_ids = [entry.get('prop_id', '') or '' for entry in triggered]
    prop_id = prop_ids[0] if prop_ids else ''
    on = bool(enabled)

    def clicked(fragment):
        return any(fragment in item for item in prop_ids)

    def trigger_prop(fragment):
        """The prop id of the specific input that fired, for pattern indices."""
        for entry in triggered:
            if fragment in (entry.get('prop_id') or ''):
                return entry.get('prop_id') or ''
        return prop_id

    def clicked_n(fragment):
        """True only when that component was actually clicked.

        A pattern-matching ALL input also fires when new components appear (a
        new page renders new + slots). Checking `any(n_clicks)` from older
        clicks would then open the wrong panel, so use the triggered value.
        """
        for entry in triggered:
            if fragment in (entry.get('prop_id') or ''):
                try:
                    return int(entry.get('value') or 0) > 0
                except (TypeError, ValueError):
                    return False
        return False

    def tab_style(active):
        return {'display': 'block' if active else 'none', 'width': '100%',
                'border': f'1px dashed {BRAND_PRIMARY}',
                'background': LIGHT_CARD, 'color': BRAND_PRIMARY,
                'fontSize': '18px', 'cursor': 'pointer'}

    def btn_style(active):
        return {'display': 'none'} if not active else {'marginLeft': '6px'}

    def page_btn_style(active, current_tab):
        hidden_tab = current_tab in ('home_tab', DefaultDashboard.XAPI_TAB_ID)
        return {'display': 'none'} if not active or hidden_tab else {'marginLeft': '6px'}

    def open_panel(mode, kind=None):
        # Turning a panel on also switches edit mode on: show the edit buttons
        # and the tab (+), then reveal the floater.
        return (True,
                I18n.t('edit.mode.disable'),
                page_btn_style(True, tab), btn_style(True),
                tab_style(True), _FLOATER_VISIBLE, mode, None, None, kind)

    def close_panel():
        # Closing the floater keeps edit mode on but hides the window; buttons
        # and tab reflect the current edit mode.
        return (on, no_update, page_btn_style(on, tab), btn_style(on),
                tab_style(on), _FLOATER_HIDDEN, None, None, None, None)

    if clicked('edit-toggle.n_clicks'):
        try:
            click_count = int(edit_n or 0)
        except (TypeError, ValueError):
            click_count = 0
        if click_count <= 0:
            raise PreventUpdate
        # The click counter is the authoritative toggle state. The edit-mode
        # Store can be stale if a tab-value redraw raced this request; toggling
        # the stale State would make the Edit button appear to do nothing.
        on = bool(click_count % 2)
        return (on,
                I18n.t('edit.mode.disable' if on else 'edit.mode.enable'),
                page_btn_style(on, tab), btn_style(on),
                tab_style(on), _FLOATER_HIDDEN, None, None, None, None)
    if (clicked('edit-floater-close.n_clicks') and int(close_n or 0) > 0
            or clicked('item-cancel.n_clicks') and int(cancel_n or 0) > 0):
        return close_panel()
    if clicked(NEW_TAB_ADD_ID + '.n_clicks') and int(new_tab_n or 0) > 0:
        # Creating a page opens the combined title + layout panel.
        return open_panel('new-page')
    if clicked('page-add.n_clicks') and int(page_add_n or 0) > 0:
        return close_panel()
    if clicked('t-mon-tabs.value'):
        # Visiting a tab only closes the floater. Do not write edit-mode from
        # this callback: tab children are rebuilt when edit-mode changes, and
        # the resulting tab-value event can race the original Edit click with
        # a stale State value and immediately turn edit mode back off.
        return (no_update, no_update, no_update, no_update, no_update,
                _FLOATER_HIDDEN, None, None, None, None)
    if clicked('edit-page-button.n_clicks') and int(page_n or 0) > 0:
        return open_panel('edit-page')
    if clicked('edit-config-button.n_clicks') and int(config_n or 0) > 0:
        return open_panel('config')
    if not on:
        raise PreventUpdate
    if clicked('filter-add-slot') and clicked_n('filter-add-slot'):
        raw_target = _pattern_index(trigger_prop('filter-add-slot'), '.n_clicks')
        target = str(raw_target) if raw_target else page_key(tab)
        if target and not target.startswith(PAGE_TAB_PREFIX):
            target = PAGE_TAB_PREFIX + target
        return (on, no_update, no_update, no_update,
                no_update, _FLOATER_VISIBLE, 'create', target, None,
                'filter-multi')
    if clicked('item-add-slot') and clicked_n('item-add-slot'):
        raw_target = _pattern_index(trigger_prop('item-add-slot'), '.n_clicks')
        target = str(raw_target) if raw_target else ''
        return (on, no_update, no_update, no_update,
                no_update, _FLOATER_VISIBLE, 'create', target or page_key(tab),
                None, 'bar')
    if clicked('item-edit') and clicked_n('item-edit'):
        raw_item = _pattern_index(trigger_prop('item-edit'), '.n_clicks')
        raw_item = str(raw_item or '')
        edit_target = page_key(tab)
        is_filter = raw_item.startswith('filter:')
        if is_filter:
            owner = raw_item[len('filter:'):].rsplit(':', 1)[0]
            edit_target = (None if owner == 'shared' else
                           owner if owner.startswith(PAGE_TAB_PREFIX)
                           else f'{PAGE_TAB_PREFIX}{owner}' if owner else edit_target)
        return (on, no_update, no_update, no_update,
                no_update, _FLOATER_VISIBLE, 'create', edit_target,
                {'index': raw_item}, 'filter-multi' if is_filter else 'visualisation')
    if clicked('default-graph-edit') and clicked_n('default-graph-edit'):
        return (on, no_update, no_update, no_update,
                no_update, _FLOATER_VISIBLE, 'create', no_update,
                {'index': f"default:{_pattern_index(trigger_prop('default-graph-edit'), '.n_clicks')}"},
                'bar')
    if clicked('item-add.n_clicks') and int(add_n or 0) > 0:
        return (on, no_update, no_update, no_update,
                no_update, _FLOATER_VISIBLE, 'create', page_key(tab), None, 'bar')
    raise PreventUpdate


@callback(
    [
        Output('item-kind', 'value'),
        Output('item-column', 'value'),
        Output('item-chart-type', 'value'),
        Output('item-title', 'value'),
        Output('item-xlabel', 'value'),
        Output('item-ylabel', 'value'),
        Output('item-y', 'value'),
        Output('item-aggregation', 'value'),
        Output('item-filter-name', 'value'),
        Output('item-filter-hidden', 'value'),
        Output('item-filter-target-tab', 'value'),
        Output('item-filter-values', 'value'),
    ],
    [Input('item-edit-index', 'data'), Input('floater-item-kind', 'data')],
    [
        State('edit-floater-target', 'data'),
        State('created-charts', 'data'),
        State('page-filters', 'data'),
        State('dashboard-pages', 'data'),
        State('default-graph-overrides', 'data'),
        State('item-filter-target-tab', 'options'),
    ],
)
def prefill_item_modal(edit_index, floater_kind, target, charts, filters, pages,
                       overrides=None, tab_options=None):
    """Fill the popup with the graph and filter being edited."""
    if not isinstance(edit_index, dict) or not edit_index.get('index'):
        # New filters default to the page that opened the editor.
        kind = floater_kind or 'bar'
        if kind in ('filter-multi', 'filter-single'):
            target_id = str(target or '').removeprefix(PAGE_TAB_PREFIX)
            available = {option.get('value') for option in (tab_options or [])}
            default_value = [target_id] if target_id in available else (
                [tab_options[0]['value']] if tab_options else [])
            return (kind, None, no_update, '', '', '', None, no_update,
                    '', [], default_value, [])
        return (kind, None, no_update, '', '', '', None, no_update,
                no_update, no_update, no_update, no_update)
    if str(edit_index['index']).startswith('default:'):
        key = str(edit_index['index'])[len('default:'):]
        spec = default_graph_spec(find_default_graph(key))
        if spec is None:
            raise PreventUpdate
        override = (overrides or {}).get(key)
        if isinstance(override, dict):
            merged = normalise_spec({**spec, **override})
            if merged is not None:
                spec = merged
        return (spec['type'], spec['x'], spec['type'],
                spec.get('title') or '', spec.get('x_label') or '',
                spec.get('y_label') or '', spec.get('y') or COUNT_LABEL,
                spec.get('aggregation') or 'count',
                no_update, no_update, no_update, no_update)
    kind, separator, raw_index = str(edit_index['index']).partition(':')
    if not separator:
        raise PreventUpdate
    owner_key = None
    if kind == 'filter':
        owner_key, owner_separator, raw_index = raw_index.rpartition(':')
        if not owner_separator or owner_key == 'shared':
            owner_key = None
        else:
            owner_key = f'{PAGE_TAB_PREFIX}{owner_key}'
    try:
        index = int(raw_index)
    except ValueError:
        raise PreventUpdate
    target_charts, target_filters = items_for_key(
        owner_key or str(target), pages, charts, filters)
    if kind == 'filter' and owner_key is None and raw_index.isdigit():
        target_filters = filters or []
    if kind == 'filter':
        if not (0 <= index < len(target_filters)):
            raise PreventUpdate
        spec = target_filters[index]
        mode = spec.get('mode') if isinstance(spec, dict) else None
        values = spec.get('values') or []
        kind = 'filter-single' if mode == 'single' else 'filter-multi'
        selected_value = (values[0] if values else None) if mode == 'single' else values
        selected_targets = spec.get('target_tab')
        if isinstance(selected_targets, str):
            selected_targets = [selected_targets] if selected_targets else []
        if not selected_targets:
            selected_targets = [str(owner_key or target or '').removeprefix(PAGE_TAB_PREFIX)]
        return (kind,
                spec.get('column') if isinstance(spec, dict) else None,
                no_update, '', '', '', None, no_update,
                spec.get('name') or '',
                ['hidden'] if spec.get('hidden') else [],
                selected_targets,
                selected_value)
    if not (0 <= index < len(target_charts)):
        raise PreventUpdate
    spec = target_charts[index] if isinstance(target_charts[index], dict) else {}
    chart_type = spec.get('type') if spec.get('type') in CHART_TYPES else 'bar'
    return (chart_type, spec.get('x'), chart_type,
            spec.get('title') or '', spec.get('x_label') or '',
            spec.get('y_label') or '', spec.get('y') or COUNT_LABEL,
            spec.get('aggregation') or 'count',
            no_update, no_update, no_update, no_update)


@callback(
    [
        Output('item-game', 'options'),
        Output('item-column', 'options'),
        Output('item-target', 'options'),
        Output('item-target', 'value'),
        Output('item-mode', 'options'),
        Output('item-mode', 'value'),
        Output('item-game-div', 'style'),
        Output('item-column-div', 'style'),
        Output('item-target-div', 'style'),
        Output('item-mode-div', 'style'),
        Output('item-labels-div', 'style'),
        Output('item-y', 'options'),
        Output('item-value-div', 'style'),
        Output('item-filter-fields-div', 'style'),
        Output('item-visualisation-fields', 'style'),
        Output('item-filter-fields', 'style'),
        Output('item-filter-hidden-div', 'style'),
        Output('item-filter-values-div', 'style'),
        Output('item-filter-values', 'multi'),
        Output('item-filter-target-tab', 'options'),
        Output('item-filter-values', 'options'),
    ],
    [
        Input('item-kind', 'value'),
        Input('lrs-data-version', 'data'),
        Input('output-t-mon', 'style'),
        Input('dashboard-pages', 'data'),
        Input('item-column', 'value'),
        Input('item-filter-hidden', 'value'),
    ],
)
def update_item_modal_fields(kind, lrs_version=None, panel_style=None, pages=None,
                             column=None, hidden_values=None):
    """Offer the columns a generic chart or filter needs.

    The game, target and mode pickers belonged to the removed named-visual
    catalogue. They stay in the layout with stable ids but are never populated.
    """
    is_filter = kind in ('filter-multi', 'filter-single')
    hidden_style = (_MODAL_VISIBLE if is_filter else _MODAL_HIDDEN)
    values_style = (_MODAL_VISIBLE if is_filter and hidden_values
                    and 'hidden' in hidden_values else _MODAL_HIDDEN)
    values_multi = kind == 'filter-multi'
    if panel_style != {'display': 'block'} or not TMonWidgets.xapiData:
        column_style = (_MODAL_VISIBLE if kind in CHART_TYPES or is_filter
                        else _MODAL_HIDDEN)
        filter_style = _MODAL_VISIBLE if is_filter else _MODAL_HIDDEN
        labels_style = _MODAL_VISIBLE if kind in CHART_TYPES else _MODAL_HIDDEN
        return ([], [], [], None, [], None,
                _MODAL_HIDDEN, column_style, _MODAL_HIDDEN, _MODAL_HIDDEN,
                labels_style, [], labels_style, filter_style,
                _MODAL_VISIBLE if kind in CHART_TYPES else _MODAL_HIDDEN,
                _MODAL_VISIBLE if is_filter else _MODAL_HIDDEN,
                hidden_style, values_style, values_multi, [], [])
    df = pd.json_normalize(TMonWidgets.xapiData)
    df = resolve_actor_name_column(df)
    columns = [{'label': column, 'value': column}
               for column in filterable_columns(df)]
    column_style = (_MODAL_VISIBLE if kind in CHART_TYPES
                    or kind in ('filter-multi', 'filter-single') else _MODAL_HIDDEN)
    labels_style = _MODAL_VISIBLE if kind in CHART_TYPES else _MODAL_HIDDEN
    filter_style = (_MODAL_VISIBLE if kind in ('filter-multi', 'filter-single')
                    else _MODAL_HIDDEN)
    tab_options = [
        {'label': page.get('name') or page.get('id'), 'value': str(page.get('id'))}
        for page in pages or []
        if isinstance(page, dict) and page.get('id')
        and str(page.get('id')) not in ('home_tab', DefaultDashboard.XAPI_TAB_ID)
    ]
    selected_values = filter_options(df, column) if column else []
    y_options = ([{'label': COUNT_LABEL, 'value': COUNT_LABEL}] + [
        {'label': column, 'value': column} for column in numeric_columns(df)])
    return ([], columns, [], None, [], None,
            _MODAL_HIDDEN, column_style, _MODAL_HIDDEN, _MODAL_HIDDEN,
            labels_style, y_options, labels_style, filter_style,
            _MODAL_VISIBLE if kind in CHART_TYPES else _MODAL_HIDDEN,
            _MODAL_VISIBLE if is_filter else _MODAL_HIDDEN,
            hidden_style, values_style, values_multi,
            tab_options, selected_values)


@callback(
    Output('item-preview', 'children'),
    [
        Input('edit-floater-mode', 'data'),
        Input('item-kind', 'value'),
        Input('item-column', 'value'),
        Input('item-y', 'value'),
        Input('item-aggregation', 'value'),
        Input('item-title', 'value'),
        Input('item-xlabel', 'value'),
        Input('item-ylabel', 'value'),
        Input('lrs-data-version', 'data'),
    ],
)
def render_item_preview(mode, kind, column, y, aggregation, title,
                        x_label, y_label, lrs_version):
    """Show the chart built from the current form before it is saved."""
    if mode != 'create' or kind not in CHART_TYPES or not column:
        return []
    df = pd.json_normalize(TMonWidgets.xapiData or [])
    if df.empty:
        return []
    df = resolve_actor_name_column(df)
    spec = normalise_spec({
        'type': kind, 'x': column, 'y': y or COUNT_LABEL,
        'aggregation': aggregation or 'count',
        'title': title, 'x_label': x_label, 'y_label': y_label,
    }, df)
    if spec is None:
        return []
    return [
        html.H4(I18n.t('visual.preview'), style={'margin': '12px 0 4px'}),
        dcc.Graph(figure=build_chart(df, spec),
                  config={'displayModeBar': False}),
    ]


@callback(
    Output('default-graph-overrides', 'data'),
    [
        Input('item-add', 'n_clicks'),
        Input('config-command', 'data'),
    ],
    [
        State('item-edit-index', 'data'),
        State('default-graph-overrides', 'data'),
        State('item-kind', 'value'),
        State('item-column', 'value'),
        State('item-y', 'value'),
        State('item-aggregation', 'value'),
        State('item-title', 'value'),
        State('item-xlabel', 'value'),
        State('item-ylabel', 'value'),
    ],
)
def update_default_graph_overrides(add_n, command, edit_index, overrides,
                                   kind, column, y, aggregation,
                                   title, x_label, y_label):
    """Save an admin's edit of a default graph, and load overrides from a config."""
    if not is_admin():
        # Only an administrator may change what the default dashboard shows.
        raise PreventUpdate
    triggered = dash.callback_context.triggered
    prop_id = triggered[0]['prop_id'] if triggered else ''
    if ('config-command' in prop_id and isinstance(command, dict)
            and command.get('config')):
        imported = dict(command['config'].get('default_graph_overrides') or {})
        if command.get('action') == 'append':
            merged = dict(overrides or {})
            merged.update(imported)
            return merged
        return imported
    key = _default_edit_key(edit_index)
    if 'item-add' not in prop_id or int(add_n or 0) <= 0 or not key:
        raise PreventUpdate
    spec = normalise_spec({
        'type': kind, 'x': column, 'y': y or COUNT_LABEL,
        'aggregation': aggregation or 'count',
        'title': title, 'x_label': x_label, 'y_label': y_label,
    })
    if spec is None:
        raise PreventUpdate
    updated = dict(overrides or {})
    updated[key] = spec
    return updated


@callback(
    [
        Output('dashboard-pages', 'data', allow_duplicate=True),
        Output('dashboard-save-status', 'children', allow_duplicate=True),
    ],
    Input('graph-layout', 'value'),
    Input('graph-rows', 'value'),
    Input('graph-columns', 'value'),
    Input('graph-vertical-count', 'value'),
    Input('graph-horizontal-count', 'value'),
    Input('graph-split-columns', 'value'),
    Input({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
    [
        State('t-mon-tabs', 'value'),
        State('dashboard-pages', 'data'),
        State('graph-split-counts-data', 'data'),
        State('url', 'pathname'),
        State('default-graph-overrides', 'data'),
        State('activity-filter-hidden', 'data'),
        State('edit-floater-mode', 'data'),
    ],
    prevent_initial_call=True,
)
def persist_page_layout(layout, rows, columns, vertical_count,
                        horizontal_count, split_columns, split_counts,
                        tab, pages, split_counts_data, pathname,
                        default_overrides, hidden, floater_mode=None):
    """Persist layout changes only on the selected custom tab and reindex its charts."""
    if floater_mode == 'new-page':
        # These controls are shared by every page. While composing a new page,
        # their changes are a draft for that page and must not mutate the page
        # currently selected behind the floater.
        raise PreventUpdate
    page = page_by_key(pages, tab) if isinstance(tab, str) else None
    if page is None or layout not in {value for value, _ in GRAPH_LAYOUT_OPTIONS}:
        raise PreventUpdate

    updated_pages = [dict(item) for item in (pages or []) if isinstance(item, dict)]
    updated_page = page_by_key(updated_pages, tab)
    updated_page['layout'] = page_layout_from_controls(
        layout, rows, columns, vertical_count, horizontal_count, split_columns,
        split_counts or split_counts_data)
    updated_page['charts'] = reflow_chart_positions(
        updated_page.get('charts') or [], updated_page.get('layout') or {},
        reset_grid=True)

    try:
        identity = dashboard_context(pathname)
        if identity is None:
            raise ValueError('Dashboard URL does not identify a SIMVA dashboard.')
        simlet_id, session_id, dashboard_id = identity
        document = load_dashboard(dashboard_id, simlet_id, session_id) or build_document()
        document['tabs'] = updated_pages
        document['active_tab'] = tab
        document['default_graph_overrides'] = default_overrides or document.get(
            'default_graph_overrides', {})
        document['hidden_activities'] = list(hidden or document.get(
            'hidden_activities', []))
        save_dashboard(dashboard_id, document, simlet_id, session_id)
        status = I18n.t('dashboard.saved')
    except (OSError, TypeError, ValueError) as error:
        status = f"{I18n.t('dashboard.save_error')}: {error}"
    return updated_pages, status


@callback(
    [
        Output('dashboard-pages', 'data', allow_duplicate=True),
        Output('dashboard-save-status', 'children', allow_duplicate=True),
    ],
    Input('chart-position-drop', 'data'),
    [
        State('dashboard-pages', 'data'),
        State('t-mon-tabs', 'value'),
        State('url', 'pathname'),
        State('default-graph-overrides', 'data'),
        State('activity-filter-hidden', 'data'),
        State('edit-mode', 'data'),
    ],
    prevent_initial_call=True,
)
def persist_chart_position_drop(drop, pages, tab, pathname, default_overrides, hidden,
                                edit_mode=False):
    """Swap dragged chart positions and persist the updated page document."""
    if not edit_mode or not isinstance(drop, dict) or not isinstance(tab, str):
        raise PreventUpdate
    target = str(drop.get('target') or '')
    if target != tab or not target.startswith(PAGE_TAB_PREFIX):
        raise PreventUpdate

    updated_pages = [dict(page) for page in pages or []
                     if isinstance(page, dict)]
    page = page_by_key(updated_pages, target)
    if page is None:
        raise PreventUpdate
    charts = ordered_charts(page.get('charts') or [])
    try:
        source = int(drop.get('source'))
        destination = int(drop.get('destination'))
    except (TypeError, ValueError):
        raise PreventUpdate
    if source == destination or min(source, destination) < 0 \
            or max(source, destination) >= len(charts):
        raise PreventUpdate

    page['charts'] = swap_chart_positions(
        charts, source, destination, page.get('layout') or {})
    try:
        identity = dashboard_context(pathname)
        if identity is None:
            raise ValueError('Dashboard URL does not identify a SIMVA dashboard.')
        simlet_id, session_id, dashboard_id = identity
        document = load_dashboard(dashboard_id, simlet_id, session_id) or build_document()
        document['tabs'] = updated_pages
        document['active_tab'] = tab
        document['default_graph_overrides'] = default_overrides or document.get(
            'default_graph_overrides', {})
        document['hidden_activities'] = list(hidden or document.get(
            'hidden_activities', []))
        save_dashboard(dashboard_id, document, simlet_id, session_id)
        status = I18n.t('dashboard.saved')
    except (OSError, TypeError, ValueError) as error:
        status = f"{I18n.t('dashboard.save_error')}: {error}"
    return updated_pages, status


@callback(
    [
        Output('graph-layout', 'value', allow_duplicate=True),
        Output('graph-rows', 'value'),
        Output('graph-columns', 'value'),
        Output('graph-page', 'value'),
        Output('graph-vertical-count', 'value'),
        Output('graph-horizontal-count', 'value'),
        Output('graph-split-columns', 'value'),
        Output('graph-split-counts-data', 'data'),
        Output({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
    ],
    [Input('config-command', 'data'), Input('t-mon-tabs', 'value')],
    [State('dashboard-pages', 'data')],
    prevent_initial_call=True,
)
def apply_config_layout(command, tab=None, pages=None):
    """Restore layout controls from a config or the selected custom page."""
    triggered = dash.callback_context.triggered or [{}]
    if 'config-command' in (triggered[0].get('prop_id') or ''):
        if not command or not command.get('config'):
            raise PreventUpdate
        config = command['config']
        # The active tab is selected from the current full URL. Prefer that
        # value when restoring layout; the saved active_tab is only a fallback
        # for configs opened without an explicit tab selection.
        config_tab = tab or config.get('active_tab')
        config_tabs = config.get('tabs') or []
        if isinstance(config_tabs, list) and isinstance(config_tab, str):
            selected_page = next((page for page in config_tabs
                                  if isinstance(page, dict)
                                  and (page.get('id') == config_tab
                                       or f"{PAGE_TAB_PREFIX}{page.get('id')}" == config_tab)),
                                 None)
        else:
            selected_page = None
        layout = (selected_page or {}).get('layout') or {}
    elif isinstance(tab, str) and tab.startswith(PAGE_TAB_PREFIX):
        page = page_by_key(pages, tab)
        if page is None:
            raise PreventUpdate
        layout = page.get('layout') or {}
    else:
        raise PreventUpdate

    # The hidden controls are shared UI state, but their values are always
    # restored from the selected page. A page with no layout starts from the
    # standard defaults rather than inheriting the previous tab's settings or
    # a dashboard-level legacy layout.
    layout_name = layout.get('graph-layout', 'one')
    rows = layout.get('graph-rows', 1 if layout_name == 'one' else 3)
    columns = layout.get('graph-columns', 1 if layout_name in ('one', 'vertical') else 2)
    vertical_count = layout.get(
        'graph-vertical-count', rows if layout_name == 'vertical' else 3)
    horizontal_count = layout.get(
        'graph-horizontal-count', columns if layout_name == 'horizontal' else 2)
    split_columns = layout.get('graph-split-columns', 2)
    split_counts_value = layout.get('graph-split-counts', [2, 2])
    restored = page_layout_from_controls(
        layout_name, rows, columns, vertical_count, horizontal_count,
        split_columns, split_counts_value)
    # The persisted layout stores only fields used by its selected mode; supply
    # defaults to the hidden editor controls for every inactive mode.
    restored.setdefault('graph-rows', rows)
    restored.setdefault('graph-columns', columns)
    restored.setdefault('graph-vertical-count', vertical_count)
    restored.setdefault('graph-horizontal-count', horizontal_count)
    restored.setdefault('graph-split-columns', split_columns)
    restored.setdefault('graph-split-counts', split_counts_value)
    try:
        restored['graph-page'] = max(1, int(layout.get('graph-page', 1) or 1))
    except (TypeError, ValueError):
        restored['graph-page'] = 1
    split_counts = restored['graph-split-counts']
    return (restored['graph-layout'], restored['graph-rows'],
            restored['graph-columns'], restored['graph-page'],
            restored['graph-vertical-count'],
            restored['graph-horizontal-count'],
            restored['graph-split-columns'], split_counts,
            split_counts + [no_update] *
            (MAX_GRAPHS_PER_PAGE - len(split_counts)))


@callback(
    [
        Output('config-download', 'data'),
        Output('config-command', 'data'),
        Output('config-pending', 'data'),
        Output('config-confirm-modal', 'style'),
        Output('config-saved-dropdown', 'options'),
        Output('config-status', 'children'),
    ],
    [
        Input('config-export', 'n_clicks'),
        Input('config-save', 'n_clicks'),
        Input('config-import', 'contents'),
        Input('config-load', 'n_clicks'),
        Input('config-delete', 'n_clicks'),
        Input('config-refresh', 'n_clicks'),
        Input('config-confirm-replace', 'n_clicks'),
        Input('config-confirm-append', 'n_clicks'),
        Input('config-confirm-cancel', 'n_clicks'),
        Input('output-t-mon', 'style'),
    ],
    [
        State('config-name-input', 'value'),
        State('config-saved-dropdown', 'value'),
        State('config-pending', 'data'),
        State('created-charts', 'data'),
        State('page-filters', 'data'),
        State('dashboard-pages', 'data'),
        State('t-mon-tabs', 'value'),
        State('graph-layout', 'value'),
        State('graph-rows', 'value'),
        State('graph-columns', 'value'),
        State('graph-vertical-count', 'value'),
        State('graph-horizontal-count', 'value'),
        State('graph-split-columns', 'value'),
        State('graph-split-counts-data', 'data'),
        State({'type': 'graph-split-count', 'index': dash.dependencies.ALL}, 'value'),
        State('activity-filter-hidden', 'data'),
        State('default-graph-overrides', 'data'),
    ],
)
def handle_config_actions(export_n, save_n, import_contents, load_n, delete_n,
                          refresh_n, replace_n, append_n, cancel_n, panel_style,
                          name, selected, pending, charts, filters, pages, tab,
                          graph_layout, graph_rows, graph_columns, graph_page,
                          vertical_count, horizontal_count, split_columns,
                          split_counts_data, split_counts, hidden,
                          default_overrides=None):
    """Export, save, load, delete and import a dashboard configuration."""
    triggered = dash.callback_context.triggered
    prop_id = triggered[0]['prop_id'] if triggered else ''

    def result(status='', command=no_update, pending_value=no_update,
               options=no_update, download=no_update, modal=no_update):
        return (download, command, pending_value, modal, options, status)

    def document():
        return current_config(
            charts, filters, pages,
            {
                'graph-layout': graph_layout, 'graph-rows': graph_rows,
                'graph-columns': graph_columns, 'graph-page': 1,
                'graph-vertical-count': vertical_count,
                'graph-horizontal-count': horizontal_count,
                'graph-split-columns': split_columns,
                'graph-split-counts': (split_counts or split_counts_data or []),
            },
            {'actor.name': [], 'object.id': []},
            hidden or [], tab, default_overrides,
        )

    if 'config-export' in prop_id and int(export_n or 0) > 0:
        return result(
            download={'content': serialize_config(document()),
                      'filename': 'tmon-dashboard.json'},
            status=I18n.t('config.status'),
        )
    if 'config-save' in prop_id and int(save_n or 0) > 0:
        try:
            safe = save_named(name or 'dashboard', document())
            status = f"{I18n.t('config.status')}: {safe}"
        except ValueError as error:
            status = str(error)
        return result(status=status,
                      options=[{'label': item, 'value': item}
                               for item in list_saved()])
    if 'config-import' in prop_id and import_contents:
        try:
            parsed = import_config(import_contents)
        except ValueError as error:
            return result(status=str(error), modal=_MODAL_HIDDEN)
        return result(pending_value=parsed, modal=_MODAL_VISIBLE)
    if 'config-load' in prop_id and int(load_n or 0) > 0:
        if not selected:
            return result(status=I18n.t('config.name'))
        try:
            parsed = load_named(selected)
        except ValueError as error:
            return result(status=str(error))
        return result(
            command={'action': 'replace', 'config': parsed,
                     'persist': True, 'nonce': uuid.uuid4().hex},
            status=I18n.t('config.status'),
        )
    if 'config-delete' in prop_id and int(delete_n or 0) > 0:
        if selected:
            try:
                delete_named(selected)
            except ValueError as error:
                return result(status=str(error))
        return result(
            status=I18n.t('config.status'),
            options=[{'label': item, 'value': item} for item in list_saved()],
        )
    if ('config-confirm-replace' in prop_id and int(replace_n or 0) > 0
            or 'config-confirm-append' in prop_id and int(append_n or 0) > 0):
        action = 'replace' if 'config-confirm-replace' in prop_id else 'append'
        if not pending:
            return result(modal=_MODAL_HIDDEN)
        return result(
            command={'action': action, 'config': pending,
                     'persist': True, 'nonce': uuid.uuid4().hex},
            pending_value=None, modal=_MODAL_HIDDEN,
            status=I18n.t('config.status'),
        )
    if 'config-confirm-cancel' in prop_id and int(cancel_n or 0) > 0:
        return result(pending_value=None, modal=_MODAL_HIDDEN)
    if 'output-t-mon' in prop_id and panel_style == {'display': 'block'}:
        return result(options=[{'label': item, 'value': item}
                               for item in list_saved()])
    raise PreventUpdate
