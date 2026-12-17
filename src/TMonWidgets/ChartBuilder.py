"""
Build a chart out of the loaded xAPI statements, from a small description of it.

This module answers one question: given a chart type, a column to put on each axis
and how to reduce the statements, what does that look like? It works on any statement
set. The default dashboard's graphs are defined in `config/default-dashboard.json`
and drawn by `GraphTypes`; what is built here is the user's own chart.

A description is kept as plain data, so the dashboard can hold several of them, redraw
them whenever the data or the filters change, and carry them in a link.
"""
import base64
import math
import numbers

import pandas as pd
import plotly.express as px

from TMonWidgets.EmptyFigure import no_data_figure
from TMonWidgets.ValueLabels import full_url_map, hover_values, shorten_url_value

# Chart types offered. A pie reads a single column of values against labels, which is
# why it is drawn apart from the other three.
CHART_TYPES = ("bar", "line", "pie", "scatter")

# How the statements of a group are reduced to the number a bar or a point shows.
AGGREGATIONS = ("count", "sum", "mean", "nunique", "value")

AGGREGATION_LABELS = {
    "count": "number of statements",
    "sum": "sum",
    "mean": "mean",
    "nunique": "number of different values",
    "value": "value",
}

# Choice offered where a chart counts statements rather than measuring a value.
COUNT_LABEL = "(count of statements)"

# Column holding the statement timestamps, which is a date and not a text to group by.
TIME_COLUMN = "timestamp"

# Separator and placeholder of the compact form a description takes in a link. None of
# the values can hold a vertical bar: they are a chart type, two column names and one of
# the aggregations, none of which contains one.
SPEC_SEPARATOR = "|"
SPEC_EMPTY = "-"
CREATED_CHARTS_PARAM = "chart"

# Ceiling on how many charts the dashboard holds at once, so neither a link nor a user
# can arrive with a list long enough to be unreadable.
MAX_CREATED_CHARTS = 8

# User-authored wording on a chart. These are data, not i18n keys: they are kept on the
# spec, carried in links and saved with an ADR 0015 configuration. Absent keys leave the
# existing derived titles and column labels in place.
LABEL_KEYS = ("title", "x_label", "y_label")
MAX_LABEL_LENGTH = 120


def _encode_label(value):
    """Pack one label into a link-safe token without separators a link uses."""
    text = str(value or "")
    if not text:
        return SPEC_EMPTY
    encoded = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")
    return encoded or SPEC_EMPTY


def _decode_label(token):
    """Read a label packed by ``_encode_label``; None when the token is not one."""
    if not token or token == SPEC_EMPTY:
        return None
    try:
        padded = token + "=" * (-len(token) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def is_scalar(value):
    """
    Tell a value a chart can plot from one it cannot.

    `pandas.json_normalize` flattens the objects of a statement into columns but keeps
    its arrays whole, a statement ref or a set of context activities being the usual
    ones, and those have no place on an axis.

    Args:
        value: A cell of a statements DataFrame.

    Returns:
        bool: True when the value is a single number, a string or a boolean.
    """
    if value is None:
        return False
    if isinstance(value, numbers.Number):
        # NaN is a cell a statement left out rather than a value, and it is the one
        # number shape that cannot be plotted. A number read out of a DataFrame cell
        # is a numpy scalar (np.int64, np.float64), which also carries no chart value.
        try:
            return not math.isnan(float(value))
        except (TypeError, ValueError):
            return True
    return isinstance(value, (str, bool))


def numeric_columns(df):
    """
    Return the columns that hold a number, which is what a measured axis needs.

    Args:
        df (pandas.DataFrame): The normalized statements.

    Returns:
        list: The column names, in the order the frame holds them.
    """
    found = []
    for column in df.columns:
        present = df[column].dropna()
        if present.empty:
            continue
        if pd.api.types.is_numeric_dtype(present) or isinstance(present.iloc[0], (int, float, bool)):
            found.append(column)
    return found


def chartable_columns(df):
    """
    Return the columns that can go on an axis, texts and numbers alike.

    A column every statement left out carries no value to group by, so it is left out
    of the choices rather than offered and then refused.

    Args:
        df (pandas.DataFrame): The normalized statements.

    Returns:
        list: The column names, in the order the frame holds them.
    """
    found = []
    for column in df.columns:
        present = df[column].dropna()
        if not present.empty and is_scalar(present.iloc[0]):
            found.append(column)
    return found


def normalise_spec(spec, df=None):
    """
    Read a chart description, filling in what it leaves out and dropping what it names wrongly.

    A description may come from a link, so it is treated as input and not as intent: an
    unknown chart type falls back to a bar chart and an unknown column to the first one
    there is. Anything that cannot be drawn at all comes back as None.

    Args:
        spec (dict): The description, with the keys `type`, `x`, `y` and `aggregation`.
        df (pandas.DataFrame, optional): The statements, to check the columns against.

    Returns:
        dict or None: The description to draw, or None when there is nothing to draw.
    """
    if not isinstance(spec, dict):
        return None
    original = spec
    chart_type = spec.get("type") if spec.get("type") in CHART_TYPES else "bar"
    aggregation = spec.get("aggregation") if spec.get("aggregation") in AGGREGATIONS else "count"
    x = spec.get("x")
    y = spec.get("y") or COUNT_LABEL
    if df is not None and not df.empty:
        columns = chartable_columns(df)
        if x not in columns:
            x = columns[0] if columns else None
        if y != COUNT_LABEL and y not in numeric_columns(df):
            # A column that holds no number cannot be measured, so the chart counts
            # statements instead of failing on the value it cannot read.
            y = COUNT_LABEL
    if not x:
        return None
    spec = {"type": chart_type, "x": x, "y": y, "aggregation": aggregation}
    # Persisted chart slot; after reflow it is a contiguous page-specific order.
    try:
        position = int(original.get("position"))
    except (TypeError, ValueError):
        position = None
    if position is not None and position >= 0:
        spec["position"] = position
    # Grid coordinates are persisted independently from sequence order so a
    # user can rearrange charts without changing the page's layout settings.
    for key in ("row", "column"):
        try:
            coordinate = int(original.get(key))
        except (TypeError, ValueError):
            coordinate = None
        if coordinate is not None and coordinate >= 1:
            spec[key] = coordinate
    # Only labels actually written by a user are kept. An absent label must not appear
    # in the spec, so old links, configs and test expectations keep their short shape.
    for key in LABEL_KEYS:
        value = original.get(key)
        if isinstance(value, str) and value.strip():
            spec[key] = value.strip()[:MAX_LABEL_LENGTH]
    return spec


def describe(spec):
    """
    Return a one-line title for a chart, naming what it groups and what it shows.

    Args:
        spec (dict): The chart description.

    Returns:
        str: The user's title when they wrote one, otherwise a derived one.
    """
    if isinstance(spec, dict) and spec.get("title"):
        return str(spec["title"])
    x = str(spec.get("x") or "").split(".")[-1]
    y = spec.get("y") or COUNT_LABEL
    if y == COUNT_LABEL:
        return f"{x} - number of statements"
    if spec.get("aggregation") == "value":
        return f"{y.split('.')[-1]} by {x}"
    measure = AGGREGATION_LABELS.get(spec.get("aggregation"), spec.get("aggregation"))
    return f"{measure} of {y.split('.')[-1]} by {x}"


def _as_datetime(series):
    """
    Read a column as dates when it holds dates.

    Args:
        series (pandas.Series): The column to read.

    Returns:
        pandas.Series: The column as dates when it could be read as such, and unchanged
            otherwise, so a column of texts is still grouped as text.
    """
    try:
        return pd.to_datetime(series, format="ISO8601", utc=True, errors="raise")
    except (ValueError, TypeError):
        return series


def build_chart(df, spec):
    """
    Draw the chart a description asks for.

    Anything that leaves nothing to draw, or that cannot be measured, comes back as the
    same placeholder the other visualisations use, so a chart that cannot be built looks
    the same as one with no data instead of raising.

    Args:
        df (pandas.DataFrame): The normalized statements to draw.
        spec (dict): The chart description.

    Returns:
        plotly.graph_objects.Figure: The figure to show.
    """
    spec = normalise_spec(spec, df)
    if spec is None or df is None or df.empty:
        return no_data_figure(10)
    x, y, aggregation = spec["x"], spec["y"], spec["aggregation"]
    counting = y == COUNT_LABEL or aggregation == "count"
    showing_values = aggregation == "value" and y != COUNT_LABEL
    if counting:
        # Counting is a complete aggregation in its own right. The form may
        # retain a numeric y selection while count is selected, so do not route
        # that combination through the measured-value reductions below.
        aggregation = "count"
    data = df.copy()
    x_full = {}
    if x == TIME_COLUMN:
        data[x] = _as_datetime(data[x])
    else:
        x_full = full_url_map(data[x])
        # Identifiers such as object.id are URLs. Group by their readable last
        # segment so the x axis does not turn into a column of full IRIs. Values
        # that are not URLs come back exactly as they were.
        data[x] = data[x].map(shorten_url_value)
    if not counting:
        # The same applies to a measured axis when it holds identifiers instead of
        # numbers; a value that still does not read as a number is dropped below.
        data[y] = data[y].map(shorten_url_value)
        # A description from a link may name a column that is not a number after all;
        # the values that do not read as one are dropped rather than failing the chart.
        data[y] = pd.to_numeric(data[y], errors="coerce")
        data = data.dropna(subset=[x, y])
    else:
        data = data.dropna(subset=[x])
    if data.empty:
        return no_data_figure(10)
    grouped = data.groupby(x, dropna=False)
    if counting:
        summarised = grouped.size().rename(COUNT_LABEL).reset_index()
        value_column, value_label = COUNT_LABEL, "statements"
    elif showing_values:
        # Keep each statement's selected y value instead of collapsing the rows
        # into one statistic per x category.
        summarised = data[[x, y]].copy()
        value_column, value_label = y, y.split(".")[-1]
    else:
        # The reduction is asked of the one column rather than of the whole group: a
        # group holds text columns too, and averaging those is not a number at all.
        reduced = {
            "sum": lambda: grouped[y].sum(),
            "mean": lambda: grouped[y].mean(),
            "nunique": lambda: grouped[y].nunique(),
        }[aggregation]
        summarised = reduced().reset_index()
        value_column, value_label = y, y.split(".")[-1]
    labels = {x: x.split(".")[-1], value_column: value_label}
    if spec.get("x_label"):
        labels[x] = str(spec["x_label"])
    if spec.get("y_label"):
        labels[value_column] = str(spec["y_label"])
    if spec["type"] == "pie" and showing_values:
        figure = px.pie(summarised, names=x, values=value_column, labels=labels)
    elif spec["type"] == "pie":
        # A pie reads one column of values against labels and takes no measure of its own.
        figure = px.pie(summarised, names=x, values=value_column, labels=labels)
    elif spec["type"] == "line":
        figure = px.line(summarised, x=x, y=value_column, markers=True, labels=labels)
    elif spec["type"] == "scatter":
        figure = px.scatter(summarised, x=x, y=value_column, labels=labels)
    else:
        figure = px.bar(summarised, x=x, y=value_column, labels=labels)
    figure.update_layout(title=describe(spec))
    if x_full:
        # The axis shows the readable last segment; hovering shows the whole URL.
        figure.update_traces(
            customdata=[[full] for full in hover_values(summarised[x], x_full)],
            hovertemplate=("%{customdata[0]}<br>%{value}<extra></extra>"
                           if spec["type"] == "pie"
                           else "%{customdata[0]}<br>%{y}<extra></extra>"))
    return figure


def encode_spec(spec):
    """
    Return the compact form of a chart description, for a link.

    Args:
        spec (dict): The chart description.

    Returns:
        str or None: The description as `type|x|y|aggregation` plus, when the user wrote
            labels, three packed label tokens; or None when there is nothing to write.
    """
    if not isinstance(spec, dict):
        return None
    if not spec.get("x"):
        return None
    # Counting statements is the absence of a value to measure, so it is written as the
    # absence rather than as its label: a link stays readable, and the label changes
    # without stranding the links that already carry the charts.
    y = spec.get("y") or COUNT_LABEL
    values = [
        spec.get("type") or "",
        spec.get("x") or "",
        "" if y == COUNT_LABEL else y,
        spec.get("aggregation") or "count",
    ]
    if any(spec.get(key) for key in LABEL_KEYS):
        values.extend(_encode_label(spec.get(key)) for key in LABEL_KEYS)
    return SPEC_SEPARATOR.join(SPEC_EMPTY if not value else str(value) for value in values)


def decode_specs(value):
    """
    Read the chart descriptions a link carries.

    Args:
        value (str): The value of the link parameter, descriptions separated by commas.

    Returns:
        list: The descriptions, in the order the link lists them, without one that names
            no axis to draw, and never more than the dashboard holds.
    """
    specs = []
    for entry in (value or "").split(","):
        parts = [part if part != SPEC_EMPTY else "" for part in entry.split(SPEC_SEPARATOR)]
        parts += [""] * (3 + len(LABEL_KEYS) - len(parts))
        # A description read back is held in the same shape as one just built, so the
        # list the dashboard keeps never carries two ways of saying the same thing. The
        # link stays the short one it is, since encode_spec writes the label back as the
        # absence it was read from.
        spec = {
            "type": parts[0] or "bar",
            "x": parts[1],
            "y": parts[2] or COUNT_LABEL,
            "aggregation": parts[3] or "count",
        }
        for key, token in zip(LABEL_KEYS, parts[4:]):
            label = _decode_label(token)
            if label:
                spec[key] = label
        if spec["x"]:
            specs.append(spec)
    return specs[:MAX_CREATED_CHARTS]
