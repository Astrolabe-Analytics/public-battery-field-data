"""Read one release's own values and hooks from its loader module (docs/DESIGN_RULES.md, rule 1).

Shared modules never name a release. A release that needs special handling defines a named value or function in
its own loader file (``fielddata/loaders/<release>.py``), and shared code reads it here. The names each shared
module reads are listed in that module.
"""
from __future__ import annotations

from importlib import import_module

_MISSING = object()


def module(package: str):
    """The release's loader module, or None when the release has no loader (some candidates)."""
    name = f"fielddata.loaders.{package.replace('-', '_')}"
    try:
        return import_module(name)
    except ModuleNotFoundError as error:
        if error.name == name:
            return None
        raise


def value(package: str, name: str, default=None):
    """One release's value ``name``, or ``default`` when the release does not define it."""
    loader = module(package)
    return default if loader is None else getattr(loader, name, default)


def releases() -> list[str]:
    """Admitted releases, then candidates, in registry order."""
    from fielddata.registry import CANDIDATES, PACKAGES
    return [*PACKAGES, *(name for name in CANDIDATES if name not in PACKAGES)]


def table(name: str, packages=None) -> dict:
    """``{release: value}`` for every release that defines ``name``, in registry order."""
    result = {}
    for package in releases() if packages is None else packages:
        found = value(package, name, _MISSING)
        if found is not _MISSING:
            result[package] = found
    return result
