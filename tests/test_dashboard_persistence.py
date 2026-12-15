"""Tests for ADR 0028: durable per-user dashboards and revision history."""
import json
import os
from contextlib import contextmanager
from pathlib import Path

import dash
import pytest
from flask import Flask, session

from TMonWidgets import PageConfig, TMonWidget
from TMonWidgets.ChartBuilder import normalise_spec
from TMonWidgets.MultiSelector import normalise_filter
from TMonWidgets.PageConfig import (
    build_document,
    dashboard_context,
    dashboard_path,
    list_dashboard_history,
    load_dashboard,
    parse_document,
    revert_dashboard,
    save_dashboard,
)


CHART = normalise_spec({'type': 'bar', 'x': 'actor.name'})
FILTER = normalise_filter({
    'column': 'actor.name',
    'mode': 'single',
    'values': ['alice'],
    'name': 'Player',
    'hidden': False,
    'target_tab': ['page-one'],
})


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """An isolated dashboard root and an app context for OIDC usernames."""
    monkeypatch.setenv('TMON_DASHBOARD_ROOT', str(tmp_path))
    monkeypatch.setenv('MAX_HISTORY_PER_DASHBOARD', '20')
    app = Flask(__name__)
    app.secret_key = 'test-only'

    @contextmanager
    def as_user(username):
        with app.test_request_context('/'):
            session['oidc_auth_profile'] = {'preferred_username': username}
            yield

    return tmp_path.resolve(), as_user


def document(name='Page one'):
    return build_document(
        pages=[{
            'id': 'page-one',
            'name': name,
            'icon': 'M12 5v14M5 12h14',
            'charts': [CHART],
            'filters': [FILTER],
            'layout': {'graph-layout': 'grid', 'graph-columns': 2},
        }],
        active_tab='page:page-one',
    )


def test_dashboard_path_has_the_exact_simlet_session_user_and_dashboard_scope(
        storage):
    root, as_user = storage
    with as_user('alice'):
        path = dashboard_path('analysis', 'simlet-1', 'session-2')
    assert path == (root / 'simlets' / 'simlet-1' / 'sessions' / 'session-2'
                    / 'users' / 'alice' / 'analysis.json')


def test_dashboard_path_components_cannot_escape_the_root(storage):
    _, as_user = storage
    with as_user('alice'):
        for dashboard, simlet, session_id in (
                ('../escape', 'simlet', 'session'),
                ('dashboard', '../simlet', 'session'),
                ('dashboard', 'simlet', '../session')):
            with pytest.raises(ValueError):
                dashboard_path(dashboard, simlet, session_id)


def test_unusual_usernames_are_encoded_as_one_safe_path_component(storage):
    root, as_user = storage
    with as_user('teacher@example.com'):
        path = dashboard_path('analysis', 'simlet', 'session')
    assert path.parent.name == 'teacher%40example.com'
    assert path.parent.parent.parent == root / 'simlets' / 'simlet' / 'sessions' / 'session' / 'users'


def test_dashboard_context_reads_the_full_session_identity():
    assert dashboard_context('/simlet/s1/session/s2/dashboard/analysis') == (
        's1', 's2', 'analysis')
    assert dashboard_context('/simlet/s1/session/s2') == (
        's1', 's2', 'default')
    assert dashboard_context('/dashboard/upload') is None


def test_dashboard_round_trip_preserves_pages_charts_filters_and_layout(storage):
    _, as_user = storage
    source = document()
    with as_user('alice'):
        saved = save_dashboard('analysis', source, 'simlet', 'session')
        loaded = load_dashboard('analysis', 'simlet', 'session')
    assert loaded == saved
    assert loaded['tabs'][0]['name'] == 'Page one'
    assert loaded['tabs'][0]['icon'] == 'M12 5v14M5 12h14'
    assert loaded['tabs'][0]['charts'][0]['x'] == 'actor.name'
    assert loaded['tabs'][0]['filters'][0]['values'] == ['alice']
    assert loaded['tabs'][0]['layout']['graph-layout'] == 'grid'


def test_dashboards_are_isolated_by_user_simlet_session_and_dashboard(storage):
    _, as_user = storage
    with as_user('alice'):
        save_dashboard('analysis', document('Alice'), 'simlet-1', 'session-1')
    with as_user('bob'):
        assert load_dashboard('analysis', 'simlet-1', 'session-1') is None
        save_dashboard('analysis', document('Bob'), 'simlet-1', 'session-1')
    with as_user('alice'):
        assert load_dashboard('analysis', 'simlet-1', 'session-1')['tabs'][0]['name'] == 'Alice'
        assert load_dashboard('analysis', 'simlet-1', 'session-2') is None
        assert load_dashboard('other', 'simlet-1', 'session-1') is None
        assert load_dashboard('analysis', 'simlet-2', 'session-1') is None


def test_replacing_a_dashboard_creates_a_revision_and_prunes_the_oldest(
        storage, monkeypatch):
    _, as_user = storage
    monkeypatch.setenv('MAX_HISTORY_PER_DASHBOARD', '2')
    with as_user('alice'):
        save_dashboard('analysis', document('one'), 'simlet', 'session')
        save_dashboard('analysis', document('two'), 'simlet', 'session')
        save_dashboard('analysis', document('three'), 'simlet', 'session')
        revisions = list_dashboard_history('analysis', 'simlet', 'session')
        assert len(revisions) == 2
        history_dir = dashboard_path('analysis', 'simlet', 'session').parent / (
            '.analysis.history')
        snapshots = [parse_document(path.read_text(encoding='utf-8'))
                     for path in history_dir.glob('*.json')]
        names = [snapshot['tabs'][0]['name'] for snapshot in snapshots]
        assert names == ['three', 'two']


def test_revert_restores_a_revision_and_the_revert_can_be_undone(storage):
    _, as_user = storage
    with as_user('alice'):
        save_dashboard('analysis', document('one'), 'simlet', 'session')
        save_dashboard('analysis', document('two'), 'simlet', 'session')
        revisions = list_dashboard_history('analysis', 'simlet', 'session')
        old_revision = revisions[-1]

        reverted = revert_dashboard('analysis', 'simlet', 'session', old_revision)
        assert reverted['tabs'][0]['name'] == 'one'
        assert load_dashboard('analysis', 'simlet', 'session')['tabs'][0]['name'] == 'one'

        # Reverting snapshots the state before the revert, so the newest
        # revision is the state needed to undo it.
        newest = list_dashboard_history('analysis', 'simlet', 'session')[0]
        undone = revert_dashboard('analysis', 'simlet', 'session', newest)
        assert undone['tabs'][0]['name'] == 'two'


def test_revision_from_another_dashboard_cannot_be_applied(storage):
    _, as_user = storage
    with as_user('alice'):
        save_dashboard('one', document('one'), 'simlet', 'session')
        save_dashboard('two', document('two'), 'simlet', 'session')
        revision = list_dashboard_history('one', 'simlet', 'session')[0]
        with pytest.raises(ValueError):
            revert_dashboard('two', 'simlet', 'session', revision)


def test_atomic_write_failure_leaves_the_active_dashboard_intact(
        storage, monkeypatch):
    _, as_user = storage
    with as_user('alice'):
        target = dashboard_path('analysis', 'simlet', 'session')
        save_dashboard('analysis', document('one'), 'simlet', 'session')
        original = target.read_bytes()
        real_replace = os.replace

        def fail_active(source, destination):
            if Path(destination) == target:
                raise OSError('simulated active write failure')
            return real_replace(source, destination)

        monkeypatch.setattr(PageConfig.os, 'replace', fail_active)
        with pytest.raises(OSError, match='simulated active write failure'):
            save_dashboard('analysis', document('two'), 'simlet', 'session')
    assert target.read_bytes() == original
    assert not list(target.parent.glob('*.tmp'))


def test_revision_write_failure_leaves_the_active_dashboard_intact(
        storage, monkeypatch):
    _, as_user = storage
    with as_user('alice'):
        target = dashboard_path('analysis', 'simlet', 'session')
        save_dashboard('analysis', document('one'), 'simlet', 'session')
        original = target.read_bytes()
        real_replace = os.replace

        def fail_revision(source, destination):
            if Path(destination).parent.name == '.analysis.history':
                raise OSError('simulated revision write failure')
            return real_replace(source, destination)

        monkeypatch.setattr(PageConfig.os, 'replace', fail_revision)
        with pytest.raises(OSError, match='simulated revision write failure'):
            save_dashboard('analysis', document('two'), 'simlet', 'session')
    assert target.read_bytes() == original


def test_legacy_version_one_documents_remain_readable():
    legacy = {
        'version': 1,
        'active_tab': 'page:legacy',
        'tabs': {'custom': [{
            'id': 'legacy', 'name': 'Legacy page', 'charts': [CHART],
            'filters': [FILTER],
        }]},
        'charts': [],
        'filters': [],
        'layout': {'graph-layout': 'grid', 'graph-columns': 2},
    }
    parsed = parse_document(json.dumps(legacy))
    assert parsed['tabs'][0]['id'] == 'legacy'
    assert parsed['tabs'][0]['layout']['graph-layout'] == 'grid'


def test_history_controls_and_revert_callback_are_available(monkeypatch):
    panel = TMonWidget.edit_floater_config_panel()
    identifiers = {
        getattr(node, 'id', None)
        for node in TMonWidget._walk(panel)
    } if hasattr(TMonWidget, '_walk') else set()
    # The test module does not depend on a component-walker helper; inspect
    # the serialized component tree instead.
    serialized = json.dumps(panel.to_plotly_json(), default=str)
    assert 'dashboard-history-dropdown' in serialized
    assert 'dashboard-history-refresh' in serialized
    assert 'dashboard-history-revert' in serialized
    assert identifiers == set()


def test_opening_the_default_dashboard_loads_its_per_user_document(monkeypatch):
    class Context:
        triggered = [{'prop_id': 'output-t-mon.style'}]

    monkeypatch.setattr(dash, 'callback_context', Context())
    monkeypatch.setattr(
        TMonWidget,
        'load_dashboard',
        lambda dashboard_id, simlet_id, session_id: document('Saved default'),
    )
    path = '/simlet/simlet/session/session/dashboard/default'
    tab, command = TMonWidget.update_tab(
        {'display': 'block'}, None, path, path, '', '')
    assert tab == 'page:page-one'
    assert command['persist'] is False
    assert command['config']['tabs'][0]['name'] == 'Saved default'
