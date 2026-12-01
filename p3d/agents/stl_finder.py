"""Agent 2: STL Finder (STUB).

Job: for each DISCOVERED candidate, find a printable model and record its license.

Contract
  run(db) -> None
  For each DISCOVERED candidate:
    1. Search model sites (official APIs where they exist; Thingiverse has one).
    2. Pick the best commercially usable match, record model_url + license_raw.
    3. Call licenses.assess(license_raw, title, tags, description) -- the result
       decides the route:
         MODEL_FOUND       -> continue to economics
         NEEDS_OWN_DESIGN  -> this specific STL is blocked (NC / personal /
                              unknown license, or third-party IP); hand off to
                              the Designer (fifth path).
  Also capture creator name + URL (needed for CC BY attribution) and any
  recommended print settings / support needs, to feed filament_g and plate_hours.

Never download or store files whose license state is BLOCKED.
"""
from __future__ import annotations


def run(db) -> None:
    raise NotImplementedError("STL Finder is not implemented yet")
