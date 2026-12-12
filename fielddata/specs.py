"""Human-readable descriptions of each package, shared by the explorer app and the notebooks.

Every entry is plain language a battery engineer can read. Facts here must already be established in
the package's notebook or schema file. Nothing internal to the project goes here: this is public text.

Each release keeps its entry in its own loader as ``SPEC`` (docs/DESIGN_RULES.md rule 1). ``SPECS`` collects
them. Keys per package:
  description   one paragraph on what the package is
  systems_word  the concrete word for one monitored system ("vehicle", "storage unit")
  groups        optional: selector name and a note per group value (cao manufacturers)
  files         optional: selector name and a note per file (cao vin_1/2/3, m5bat bms/bsc)
"""

from fielddata import _release


def __getattr__(name):
    if name == "SPECS":
        return _release.table("SPEC")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
