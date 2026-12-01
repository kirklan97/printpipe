"""Agent 2b: Designer, the fifth path (STUB).

Triggered ONLY for candidates in NEEDS_OWN_DESIGN, i.e. when the problem is the
license or IP of that specific STL. The product idea (e.g. "cable organizer",
"planter") is still valid; we make an original model instead.

Contract
  run(db, candidate_id) -> path to an original model
  * Generate parametric CadQuery or OpenSCAD code, render a preview, and
    export STL/3MF. Keep it a generic design: do not replicate the blocked
    model's distinctive shapes, and never include protected characters/brands.
  * Then:  db.update(license_state="OWN_DESIGN", ...) and
           db.advance(id, OWN_DESIGN_READY, "agent:designer")
  * Original designs still go through costing, approval, and test print.
"""
from __future__ import annotations


def run(db, candidate_id: int) -> str:
    raise NotImplementedError("Designer is not implemented yet")
