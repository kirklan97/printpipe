"""Agent 4: Lister (STUB).

Job: turn a TEST_PRINT_PASSED candidate into a draft store listing.

Contract
  run(db, candidate_id) -> draft dict
  * Preconditions are enforced by workflow.py: sellable license, passed test
    print. The Lister cannot bypass them.
  * Build: title, description, tags, price (from economics), materials/colors,
    lead time (print-to-order), images (agents/images.py), and required
    attribution text for CC BY / BY-SA models.
  * Save the draft, then db.advance(id, LISTING_DRAFTED, "agent:lister").
  * A human moves it to LISTING_APPROVED. Only then publish:
       - own site: Shopify Admin API / WooCommerce REST product create
       - Etsy: Open API v3 createDraftListing (publish after review)
       - Amazon: needs seller account + SP-API; often category-gated. Do last.
  * Disclose AI-generated imagery where the platform requires it.
"""
from __future__ import annotations


def run(db, candidate_id: int) -> dict:
    raise NotImplementedError("Lister is not implemented yet")
