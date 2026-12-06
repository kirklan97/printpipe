"""Status state machine. This is where the safeguards live.

Every candidate moves through explicit states. Illegal transitions raise, so
no agent can skip a gate:

  * Nothing reaches APPROVAL without a license decision and an economics verdict.
  * Nothing is listed without a human APPROVED, a passed test print, and a
    license status that is commercial-OK or an own design.
"""
from __future__ import annotations

from enum import Enum


class Status(str, Enum):
    DISCOVERED = "DISCOVERED"                # Trend Scout found it
    MODEL_FOUND = "MODEL_FOUND"              # STL Finder attached a model + license
    NEEDS_OWN_DESIGN = "NEEDS_OWN_DESIGN"    # license/IP blocks this specific STL (fifth path)
    OWN_DESIGN_READY = "OWN_DESIGN_READY"    # Designer produced an original model
    COSTED = "COSTED"                        # Economics Analyst ran
    NO_GO = "NO_GO"                          # numbers do not work
    AWAITING_APPROVAL = "AWAITING_APPROVAL"  # human gate 1
    APPROVED = "APPROVED"
    TEST_PRINT_PENDING = "TEST_PRINT_PENDING"
    TEST_PRINT_PASSED = "TEST_PRINT_PASSED"  # human gate 2 (physical quality)
    LISTING_DRAFTED = "LISTING_DRAFTED"      # Lister wrote copy + images
    LISTING_APPROVED = "LISTING_APPROVED"    # human gate 3
    LISTED = "LISTED"
    REJECTED = "REJECTED"


S = Status

TRANSITIONS: dict[Status, set[Status]] = {
    S.DISCOVERED: {S.MODEL_FOUND, S.NEEDS_OWN_DESIGN, S.OWN_DESIGN_READY, S.REJECTED},
    S.MODEL_FOUND: {S.COSTED, S.NEEDS_OWN_DESIGN, S.REJECTED},
    S.NEEDS_OWN_DESIGN: {S.OWN_DESIGN_READY, S.REJECTED},
    S.OWN_DESIGN_READY: {S.COSTED, S.REJECTED},
    S.COSTED: {S.AWAITING_APPROVAL, S.NO_GO},
    S.NO_GO: {S.COSTED, S.REJECTED},  # allow re-costing with new inputs
    S.AWAITING_APPROVAL: {S.APPROVED, S.REJECTED},
    S.APPROVED: {S.TEST_PRINT_PENDING},
    S.TEST_PRINT_PENDING: {S.TEST_PRINT_PASSED, S.REJECTED},
    S.TEST_PRINT_PASSED: {S.LISTING_DRAFTED},
    S.LISTING_DRAFTED: {S.LISTING_APPROVED, S.TEST_PRINT_PASSED, S.REJECTED},
    S.LISTING_APPROVED: {S.LISTED},
    S.LISTED: set(),
    S.REJECTED: set(),
}

# Transitions only a human may trigger (actor must be "human").
HUMAN_ONLY = {
    (S.AWAITING_APPROVAL, S.APPROVED),
    (S.TEST_PRINT_PENDING, S.TEST_PRINT_PASSED),
    (S.LISTING_DRAFTED, S.LISTING_APPROVED),
}

# License states that allow a model to be sold as-is.
SELLABLE_LICENSE_STATES = {"COMMERCIAL_OK", "COMMERCIAL_OK_WITH_CONDITIONS", "OWN_DESIGN"}


class GateError(Exception):
    pass


def check_transition(row: dict, new: Status, actor: str) -> None:
    cur = Status(row["status"])
    if new not in TRANSITIONS[cur]:
        raise GateError(f"Illegal transition {cur.value} -> {new.value}")
    if (cur, new) in HUMAN_ONLY and actor != "human":
        raise GateError(f"{cur.value} -> {new.value} requires a human, got actor={actor!r}")

    # Content gates
    if new in (S.COSTED,) and cur in (S.MODEL_FOUND, S.OWN_DESIGN_READY, S.NO_GO):
        if row.get("license_state") not in SELLABLE_LICENSE_STATES:
            raise GateError("Cannot cost/sell a model whose license state is not sellable; use the own-design path")
    if new == S.AWAITING_APPROVAL and row.get("verdict") != "GO":
        raise GateError("Only GO verdicts can be queued for approval")
    if new in (S.LISTING_DRAFTED, S.LISTING_APPROVED, S.LISTED):
        if row.get("license_state") not in SELLABLE_LICENSE_STATES:
            raise GateError("License state does not allow listing")
        if not row.get("test_print_passed"):
            raise GateError("Test print has not passed")
