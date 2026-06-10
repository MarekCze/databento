"""On-disk layout: the contract with the C# consumer. Do not change unilaterally.

<output_root>/
  GLBX.MDP3/
    mbo/
      ES/
        2026-03-02.mbo.dbn.zst
  manifest.json
"""

from __future__ import annotations

import re
from datetime import date

# ASSUMPTION (could not verify against docs this session): batch data files are
# named like "glbx-mdp3-20260302.mbo.dbn.zst" — an 8-digit UTC date before the
# schema suffix. Non-data job files (metadata.json, symbology.json, ...) don't match.
BATCH_DATA_FILENAME = re.compile(r"(\d{4})(\d{2})(\d{2})\.[a-z0-9-]+\.dbn\.zst$")

MANIFEST_FILENAME = "manifest.json"
SYMBOLOGY_FILENAME = "symbology.json"


def parse_batch_filename(filename: str) -> date | None:
    """Extract the UTC date from a batch data filename, or None for non-data files."""
    m = BATCH_DATA_FILENAME.search(filename)
    if m is None:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def data_file_relpath(dataset: str, schema: str, symbol_root: str, day: date) -> str:
    """Path of a data file relative to output_root."""
    return f"{dataset}/{schema}/{symbol_root}/{day.isoformat()}.{schema}.dbn.zst"
