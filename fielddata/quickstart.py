"""A small first look at any release: one unit, a modest slice of rows.

Every loader answers ``fielddata.systems(package)`` and ``fielddata.load(package, ...)``, but the arguments
that keep a first load small differ by release (one month, one year, one partition, a few rows). ``EXAMPLES``
records those arguments so that ``sample(package)`` works the same way for every release and fits in a
few GB of memory.
"""
import itertools

import fielddata
from fielddata import _release

# Each release's loader holds its own small-slice arguments (docs/DESIGN_RULES.md rule 1):
#   QUICKSTART_ARGS     keyword arguments for fielddata.load() that return a small, representative slice
#   quickstart_args()   optional: fills arguments that depend on the held files (for example a first unit or session)
#   QUICKSTART_PREVIEW  True when the loader has a preview() that reads only the first rows of a file
#   QUICKSTART_PLOT     (column to plot, column for the x axis or None to use the frame's index)
#   QUICKSTART_PLOT_POINTS  True to draw summary rows as sorted points rather than a time series
_TABLES = {"EXAMPLES": "QUICKSTART_ARGS", "PLOT": "QUICKSTART_PLOT"}


def __getattr__(name):
    if name in _TABLES:
        return _release.table(_TABLES[name])
    if name == "PREVIEW":
        return {package for package, flag in _release.table("QUICKSTART_PREVIEW").items() if flag}
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def example_args(package):
    """The load() arguments used by sample() for this release."""
    args = _release.value(package, "QUICKSTART_ARGS")
    if args is None:
        raise KeyError(package)
    args = dict(args)
    fill = _release.value(package, "quickstart_args")
    return fill(args) if fill else args


def sample(package, **overrides):
    """Return a small DataFrame from one unit of ``package``. Keyword arguments replace the defaults,
    for example ``sample("rwth-home", unit="05")``."""
    args = {**example_args(package), **overrides}
    if _release.value(package, "QUICKSTART_PREVIEW", False):
        return fielddata._call(package, "preview", **args)
    frame = fielddata.load(package, **args)
    if not hasattr(frame, "columns"):  # a chunk reader: take the first chunk
        try:
            frame = next(iter(frame))
        except Exception as err:
            replacement = fielddata._not_downloaded(package, err)
            if replacement is None:
                raise
            raise replacement from err
    return frame


def plot(package, frame, ax=None):
    """Draw one signal from ``sample(package)`` and label it; returns the matplotlib axes."""
    import matplotlib.pyplot as plt
    y, x = _release.value(package, "QUICKSTART_PLOT")
    ax = ax or plt.subplots(figsize=(9, 3.5))[1]
    title = f"{package}: {y}"
    if "snippet" in frame.columns:  # snippet releases: draw one charging snippet, not hundreds on top of each other
        frame = frame[frame["snippet"] == frame["snippet"].iloc[0]]
        title += " (one snippet)"
    if x and _release.value(package, "QUICKSTART_PLOT_POINTS", False):  # summary rows, not a time series
        frame = frame.sort_values(x)
        ax.plot(frame[x], frame[y], "o", ms=3, color="#2a6f97")
    else:
        xs = frame[x] if x else frame.index
        ax.plot(xs, frame[y], lw=0.6, color="#2a6f97")
    ax.set(title=title, xlabel=x or (frame.index.name or "row"), ylabel=y)
    return ax
