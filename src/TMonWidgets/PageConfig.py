"""
Versioned configuration documents and per-user dashboard storage.

Dashboard revisions are kept beside each active JSON dashboard and scoped to
its simlet, session and authenticated user.
"""
import base64
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, unquote

from TMonWidgets.ChartBuilder import MAX_CREATED_CHARTS, normalise_spec
from TMonWidgets.MultiSelector import MAX_PAGE_FILTERS, normalise_filter

FORMAT_VERSION = 1
MAX_PAGES = 12
MAX_OVERRIDES = 100
DEFAULT_MAX_HISTORY_PER_DASHBOARD = 20
DASHBOARD_ROOT = Path(os.environ.get("TMON_DASHBOARD_ROOT", "/mnt/tmon-dashboards"))
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
LAYOUT_KEYS = (
    "graph-layout", "graph-rows", "graph-columns", "graph-page",
    "graph-split-x", "graph-split-y", "graph-vertical-count",
    "graph-horizontal-count", "graph-split-columns", "graph-split-counts",
)
_HISTORY_LOCK = threading.RLock()


def _environment_int(name, default):
    """Read a non-negative integer setting without breaking application start."""
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


MAX_HISTORY_PER_DASHBOARD = _environment_int(
    "MAX_HISTORY_PER_DASHBOARD", DEFAULT_MAX_HISTORY_PER_DASHBOARD)


def max_history_per_dashboard():
    """Current per-dashboard revision limit.

    The environment value is read for every operation so a deployment can set
    it without restarting the application. The module constant remains the
    fallback and can be overridden by tests.
    """
    configured = os.environ.get("MAX_HISTORY_PER_DASHBOARD")
    if configured is None:
        return max(0, int(MAX_HISTORY_PER_DASHBOARD))
    return _environment_int("MAX_HISTORY_PER_DASHBOARD",
                            max(0, int(MAX_HISTORY_PER_DASHBOARD)))


def dashboard_root():
    """Root directory containing all persisted session dashboards."""
    configured = os.environ.get("TMON_DASHBOARD_ROOT")
    return Path(configured) if configured else DASHBOARD_ROOT


def _clean_overrides(value):
    """Keep the graph overrides that are still chart specs T-Mon can draw."""
    if not isinstance(value, dict):
        return {}
    overrides = {}
    for key, spec in list(value.items())[:MAX_OVERRIDES]:
        if not isinstance(key, str) or not key.strip():
            continue
        normalised = normalise_spec(spec)
        if normalised is not None:
            overrides[key.strip()[:160]] = normalised
    return overrides


def _chart_location(position, layout):
    """Return a chart's one-based grid location for a page layout."""
    mode = (layout or {}).get('graph-layout', 'one')
    if mode == 'horizontal':
        return 1, position + 1
    if mode == 'grid':
        try:
            columns = max(1, int((layout or {}).get('graph-columns', 2)))
            rows = max(1, int((layout or {}).get('graph-rows', 3)))
        except (TypeError, ValueError):
            columns, rows = 2, 3
        local = position % max(1, columns * rows)
        return local // columns + 1, local % columns + 1
    if mode == 'split':
        try:
            counts = [max(0, int(value)) for value in
                      (layout or {}).get('graph-split-counts', [2, 2])]
        except (TypeError, ValueError):
            counts = [2, 2]
        counts = counts or [1]
        local = position % max(1, sum(counts))
        offset = 0
        for column, count in enumerate(counts, start=1):
            if local < offset + count:
                return local - offset + 1, column
            offset += count
    return position + 1, 1


def build_document(charts=None, filters=None, pages=None, layout=None,
                   header=None, hidden=None, active_tab=None,
                   default_graph_overrides=None):
    """Build a dashboard document with charts and filters owned by its tabs."""
    # Layout belongs to its tab, never to the dashboard as a whole. Keep the
    # argument only to migrate older callers/configs into the owning tab.
    legacy_layout = dict(layout or {})
    tabs = [dict(page) for page in pages or [] if isinstance(page, dict)]
    for tab in tabs:
        tab_charts = _clean_charts(tab.get("charts") or [])
        tab["charts"] = [dict(chart, position=index)
                          for index, chart in enumerate(tab_charts)]
    extra_charts = [chart for chart in (charts or []) if isinstance(chart, dict)]
    extra_filters = list(filters or [])
    active_id = str(active_tab or "").removeprefix("page:")
    active_owner = next((tab for tab in tabs
                         if str(tab.get("id")) == active_id), None)
    if active_owner is not None and legacy_layout and not active_owner.get("layout"):
        active_owner["layout"] = dict(legacy_layout)
    if extra_charts or extra_filters:
        active_id = str(active_tab or "").removeprefix("page:")
        owner = next((tab for tab in tabs if str(tab.get("id")) == active_id), None)
        if owner is None and tabs:
            owner = tabs[0]
        if owner is None:
            owner = {"id": "imported-visualisations",
                     "name": "Imported visualisations", "icon": "",
                     "charts": [], "filters": [], "layout": {}}
            tabs.append(owner)
        # Legacy root-level items are attached to one owner tab, and their
        # current arrangement follows those items into that tab only.
        if legacy_layout and not owner.get("layout"):
            owner["layout"] = dict(legacy_layout)
        owner_layout = owner.get('layout') if isinstance(owner.get('layout'), dict) else {}
        owner_charts = list(owner.get('charts') or []) + extra_charts
        owner["charts"] = [
            dict(chart,
                 row=chart.get('row') or _chart_location(index, owner_layout)[0],
                 column=chart.get('column') or _chart_location(index, owner_layout)[1],
                 position=index)
            for index, chart in enumerate(owner_charts)]
        owner["filters"] = list(owner.get("filters") or []) + extra_filters
    return {
        "version": FORMAT_VERSION,
        "active_tab": active_tab or "",
        "tabs": tabs,
        "global_filters": {
            "actor.name": [str(value) for value in (header or {}).get('actor.name') or []],
            "object.id": [str(value) for value in (header or {}).get('object.id') or []],
        },
        "default_graph_overrides": _clean_overrides(default_graph_overrides or {}),
        "hidden_activities": list(hidden or []),
        "layout": {},
    }


def serialize(document):
    """Serialize a configuration as readable UTF-8 JSON."""
    try:
        return json.dumps(document, indent=2, ensure_ascii=False)
    except (TypeError, ValueError) as error:
        raise ValueError("The dashboard contains a value that cannot be saved.") from error


def _clean_charts(value):
    if not isinstance(value, list):
        raise ValueError("charts must be a list")
    charts = []
    for spec in value[:MAX_CREATED_CHARTS]:
        normalised = normalise_spec(spec)
        if normalised is not None:
            charts.append(normalised)
    return charts


def _clean_filters(value):
    if not isinstance(value, list):
        raise ValueError("filters must be a list")
    filters = []
    for spec in value[:MAX_PAGE_FILTERS]:
        normalised = normalise_filter(spec)
        if normalised is not None:
            filters.append(normalised)
    return filters


def _clean_pages(value, layout=None):
    """Normalize the current tab array and discard invalid entries.

    ``layout`` is accepted for compatibility with legacy callers but is not
    inherited: each page owns its layout independently.
    """
    if not isinstance(value, list):
        raise ValueError("tabs must be a list")
    cleaned_tabs = []
    seen_ids = set()
    for page in value[:MAX_PAGES]:
        if not isinstance(page, dict):
            continue
        identifier = str(page.get("id") or "").strip()
        name = str(page.get("name") or "").strip()
        if not identifier or not name or identifier in seen_ids:
            continue
        charts = _clean_charts(page.get("charts") or [])
        # Position is a stable zero-based slot; row/column preserve the visual
        # grid location and are inferred for older documents.
        raw_layout = page.get("layout") if isinstance(page.get("layout"), dict) else {}
        for position, chart in enumerate(charts):
            chart["position"] = position
            row, column = _chart_location(position, raw_layout)
            chart.setdefault('row', row)
            chart.setdefault('column', column)
        raw_layout = page.get("layout") if isinstance(page.get("layout"), dict) else {}
        cleaned = {
            "id": identifier,
            "name": name[:80],
            "charts": charts,
            "filters": _clean_filters(page.get("filters") or []),
            "layout": {key: value for key, value in raw_layout.items()
                       if key in LAYOUT_KEYS},
        }
        if "icon" in page:
            cleaned["icon"] = str(page.get("icon") or "")[:512]
        cleaned_tabs.append(cleaned)
        seen_ids.add(identifier)
    return cleaned_tabs


def parse_document(text):
    """Validate and normalize a dashboard configuration document.

    Version-1 files that stored user tabs in ``tabs.custom`` and charts/filters
    at the root are migrated into the tab-array format. New saves always use the
    current array shape.
    """
    try:
        raw = json.loads(text)
    except (TypeError, ValueError) as error:
        raise ValueError("The file is not valid JSON.") from error
    if not isinstance(raw, dict):
        raise ValueError("The configuration must be a JSON object.")
    version = raw.get("version")
    if version != FORMAT_VERSION:
        raise ValueError(f"Unsupported configuration version: {version!r}.")
    raw_tabs = raw.get("tabs") or []
    legacy_tabs = isinstance(raw_tabs, dict)
    legacy_charts = raw.get("charts", [])
    legacy_filters = raw.get("filters", [])
    legacy_header = raw.get("header") if isinstance(raw.get("header"), dict) else {}
    global_filters = raw.get("global_filters")
    if not isinstance(global_filters, dict):
        global_filters = legacy_header
    hidden = raw.get("hidden_activities") if isinstance(raw.get("hidden_activities"), list) else []
    layout = raw.get("layout") if isinstance(raw.get("layout"), dict) else {}
    if legacy_tabs:
        # Migrate older root-level visualisations to a regular user tab. The
        # legacy dashboard layout stays at the document level; it is not copied
        # onto unrelated custom tabs.
        source_tabs = list(raw_tabs.get("custom") or [])
        if legacy_charts or legacy_filters:
            source_tabs.insert(0, {
                "id": "imported-visualisations",
                "name": "Imported visualisations", "icon": "",
                "charts": legacy_charts, "filters": legacy_filters,
                "layout": layout,
            })
    else:
        source_tabs = list(raw_tabs) if isinstance(raw_tabs, list) else []
    cleaned_tabs = _clean_pages(source_tabs)
    if legacy_tabs and cleaned_tabs and not (legacy_charts or legacy_filters):
        # Older dashboards stored their only arrangement at the document root.
        # Migrate it once to the active custom tab when no root items were moved.
        active_id = str(raw.get("active_tab") or "").removeprefix("page:")
        active_page = next((page for page in cleaned_tabs
                            if page.get("id") == active_id), cleaned_tabs[0])
        if layout and not active_page.get("layout"):
            active_page["layout"] = {
                key: value for key, value in layout.items() if key in LAYOUT_KEYS}
    return {
        "version": FORMAT_VERSION,
        "active_tab": str(raw.get("active_tab") or ""),
        "tabs": cleaned_tabs,
        "global_filters": {
            "actor.name": [str(value) for value in global_filters.get("actor.name") or []],
            "object.id": [str(value) for value in global_filters.get("object.id") or []],
        },
        "default_graph_overrides": _clean_overrides(raw.get("default_graph_overrides") or {}),
        "hidden_activities": [str(value) for value in hidden],
        # Do not retain a dashboard-wide arrangement; page layouts live only
        # under their owning tab. Legacy layouts are migrated above when there
        # are root-level charts to associate them with.
        "layout": {},
    }


def import_config(contents):
    """Parse plain JSON or a Dash upload data URI."""
    if not contents:
        raise ValueError("No configuration was provided.")
    text = str(contents)
    if text.startswith("data:"):
        try:
            text = base64.b64decode(text.split(",", 1)[1]).decode("utf-8")
        except (IndexError, ValueError, UnicodeDecodeError) as error:
            raise ValueError("The uploaded file could not be read.") from error
    return parse_document(text)


def sanitise_name(name):
    """Return a safe filename component or None."""
    candidate = str(name or "").strip()
    if not SAFE_NAME.fullmatch(candidate) or candidate in (".", ".."):
        return None
    return candidate


def _safe_component(value, label):
    """Validate an ID used as one path component."""
    candidate = str(value or "").strip()
    if not SAFE_NAME.fullmatch(candidate) or candidate in (".", ".."):
        raise ValueError(f"Invalid {label}.")
    return candidate


def _safe_user_component(value):
    """Encode an authenticated username as one non-traversing path component.

    Most OIDC usernames need no encoding and therefore appear literally in the
    path. Unusual characters are percent-encoded so two different usernames
    cannot collapse onto the same directory.
    """
    username = str(value)
    if not username or username in (".", ".."):
        raise ValueError("Invalid username.")
    encoded = quote(username, safe="._-")
    if len(encoded) > 160:
        digest = sha256(username.encode("utf-8")).hexdigest()[:16]
        encoded = f"{encoded[:120]}-{digest}"
    return encoded


def config_root():
    """Directory for non-session named configs (uploads/development fallback)."""
    configured = os.environ.get("TMON_CONFIG_DIR")
    return Path(configured) if configured else Path(tempfile.gettempdir()) / "tmon-configs"


def user_key():
    """Authenticated username, or shared for non-authenticated contexts."""
    try:
        from flask import session
        profile = session.get("oidc_auth_profile") or {}
        username = profile.get("preferred_username")
        if username:
            return _safe_user_component(username)
    except (RuntimeError, ImportError, AttributeError):
        pass
    return "shared"


def _user_dir(simlet_id=None, session_id=None):
    if simlet_id is not None:
        simlet = _safe_component(simlet_id, "simlet id")
        base = dashboard_root() / "simlets" / simlet
        if session_id is None:
            base = base / "general"
        else:
            session = _safe_component(session_id, "session id")
            base = base / "sessions" / session
        return base / "users" / user_key()
    return config_root() / user_key()


def dashboard_context(pathname):
    """Extract a validated SIMVA dashboard identity from its URL.

    Session dashboards return ``(simlet, session, dashboard)``; a simlet-level
    dashboard returns ``(simlet, None, dashboard)``. Upload and non-SIMVA paths
    have no persistent dashboard context.
    """
    if not pathname or "/simlet/" not in str(pathname):
        return None
    path = str(pathname).split("?", 1)[0].split("#", 1)[0]
    match = re.search(
        r"/simlet/([^/]+)(?:/session/([^/]+))?(?:/dashboard/([^/]*))?",
        path,
    )
    if not match:
        return None
    simlet_id = unquote(match.group(1))
    session_id = unquote(match.group(2)) if match.group(2) else None
    dashboard_id = unquote(match.group(3) or "default")
    # Some legacy links used /dashboard/tab=<tab>. They name no saved file.
    if dashboard_id.startswith("tab="):
        dashboard_id = "default"
    return (_safe_component(simlet_id, "simlet id"),
            _safe_component(session_id, "session id") if session_id else None,
            _safe_component(dashboard_id, "dashboard id"))


def dashboard_path(dashboard_id, simlet_id, session_id=None):
    """Absolute active JSON path for a named user dashboard."""
    dashboard = _safe_component(dashboard_id, "dashboard id")
    target = _user_dir(simlet_id, session_id) / f"{dashboard}.json"
    root = dashboard_root().resolve()
    resolved = target.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("The dashboard path is outside the dashboard root.")
    return resolved


def _history_dir(target):
    return target.parent / f".{target.stem}.history"


def _atomic_write(target, text):
    """Write text by replacing target atomically from its own directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp",
                                          dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _revision_files(target):
    directory = _history_dir(target)
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def _snapshot(target):
    """Keep the current valid target as a bounded, immutable revision."""
    limit = max_history_per_dashboard()
    if limit <= 0 or not target.is_file():
        return None
    text = target.read_text(encoding="utf-8")
    # Invalid files are never promoted into history.
    parse_document(text)
    history = _history_dir(target)
    history.mkdir(parents=True, exist_ok=True)
    # Make room before adding the new revision. This keeps the on-disk history
    # bounded even if the process stops immediately after this operation.
    revisions = _revision_files(target)
    while len(revisions) >= limit:
        stale = revisions.pop(0)
        stale.unlink(missing_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    revision = history / f"{timestamp}-{uuid.uuid4().hex[:8]}.json"
    _atomic_write(revision, text)
    return revision


def save_dashboard(dashboard_id, document, simlet_id, session_id=None):
    """Validate, snapshot and atomically persist a per-user dashboard."""
    target = dashboard_path(dashboard_id, simlet_id, session_id)
    parsed = parse_document(serialize(document))
    with _HISTORY_LOCK:
        if target.is_file():
            _snapshot(target)
        _atomic_write(target, serialize(parsed))
    return parsed


def load_dashboard(dashboard_id, simlet_id, session_id=None):
    """Load one dashboard by its SIMVA identity; return None if absent."""
    target = dashboard_path(dashboard_id, simlet_id, session_id)
    if not target.is_file():
        return None
    return parse_document(target.read_text(encoding="utf-8"))


def list_dashboard_history(dashboard_id, simlet_id, session_id):
    """List newest-first revision IDs for a dashboard."""
    target = dashboard_path(dashboard_id, simlet_id, session_id)
    with _HISTORY_LOCK:
        return [path.stem for path in reversed(_revision_files(target))]


def revert_dashboard(dashboard_id, simlet_id, session_id, revision_id):
    """Revert to a saved revision, snapshotting the current state first."""
    revision = _safe_component(revision_id, "revision id")
    target = dashboard_path(dashboard_id, simlet_id, session_id)
    history = _history_dir(target)
    source = history / f"{revision}.json"
    if not source.is_file():
        raise ValueError("Dashboard revision was not found.")
    parsed = parse_document(source.read_text(encoding="utf-8"))
    with _HISTORY_LOCK:
        if target.is_file():
            _snapshot(target)
        _atomic_write(target, serialize(parsed))
    return parsed


def list_saved(simlet_id=None, session_id=None):
    """Names of configurations saved for the current user."""
    directory = _user_dir(simlet_id=simlet_id, session_id=session_id)
    if not directory.is_dir():
        return []
    return sorted(path.stem for path in directory.glob("*.json"))


def save_named(name, document, simlet_id=None, session_id=None):
    """Atomically save a validated named configuration."""
    safe = sanitise_name(name)
    if safe is None:
        raise ValueError("Use a name of letters, numbers, dot, dash or underscore.")
    directory = _user_dir(simlet_id=simlet_id, session_id=session_id)
    target = directory / f"{safe}.json"
    parsed = parse_document(serialize(document))
    with _HISTORY_LOCK:
        if target.is_file():
            _snapshot(target)
        _atomic_write(target, serialize(parsed))
    return safe


def load_named(name, simlet_id=None, session_id=None):
    """Read a saved document, validating it before it is returned."""
    safe = sanitise_name(name)
    if safe is None:
        raise ValueError("Invalid configuration name.")
    source = _user_dir(simlet_id=simlet_id, session_id=session_id) / f"{safe}.json"
    if not source.is_file():
        raise ValueError(f"No saved configuration named {safe}.")
    return parse_document(source.read_text(encoding="utf-8"))


def delete_named(name, simlet_id=None, session_id=None):
    """Remove a saved configuration. Returns True when one was removed."""
    safe = sanitise_name(name)
    if safe is None:
        raise ValueError("Invalid configuration name.")
    source = _user_dir(simlet_id=simlet_id, session_id=session_id) / f"{safe}.json"
    if not source.is_file():
        return False
    source.unlink()
    history = _history_dir(source)
    if history.is_dir():
        for revision in history.glob("*.json"):
            revision.unlink(missing_ok=True)
        history.rmdir()
    return True
