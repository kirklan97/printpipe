"""License and IP-risk classification.

Two separate risks:
  1. The STL's license (can this specific file be used commercially?).
  2. Third-party IP (a CC license from the uploader does NOT clear someone
     else's trademark or character copyright).

If either blocks a specific STL, the candidate is routed to NEEDS_OWN_DESIGN
(the fifth path) -- the product *idea* can still live on as an original model.

This is a conservative heuristic, not legal advice. Unknown means "ask the creator".
"""
from __future__ import annotations

import re

COMMERCIAL_OK = "COMMERCIAL_OK"
COMMERCIAL_OK_WITH_CONDITIONS = "COMMERCIAL_OK_WITH_CONDITIONS"
NEEDS_PERMISSION = "NEEDS_PERMISSION"
BLOCKED = "BLOCKED"

# Characters/brands that make an STL risky regardless of its stated license.
# Extend this list with what you encounter. Matching is word-based, case-insensitive.
IP_KEYWORDS = [
    "pokemon", "pikachu", "nintendo", "mario", "zelda", "disney", "marvel", "avengers",
    "spiderman", "spider-man", "batman", "star wars", "mandalorian", "baby yoda", "grogu",
    "harry potter", "hogwarts", "minecraft", "fortnite", "sanrio", "hello kitty",
    "studio ghibli", "totoro", "naruto", "one piece", "dragon ball", "sonic", "lego",
    "hot wheels", "nfl", "nba", "mlb", "nhl", "fifa", "taylor swift", "stanley cup",
    "yeti", "apple", "airpods", "iphone", "rolex", "gucci", "louis vuitton", "nike",
]
# Allow generic uses of words that double as brands.
_IP_ALLOW = {"yeti": ["abominable", "snowman"], "apple": ["tree", "fruit"], "sonic": ["screwdriver"]}


def normalize(raw: str | None) -> str:
    """Lowercase and map site wording (e.g. Thingiverse's 'Creative Commons - Attribution
    - Share Alike') onto short codes like 'cc-by-sa'."""
    n = (raw or "").strip().lower().replace("–", "-").replace("—", "-")
    n = re.sub(r"[\s_]+", "-", n)
    n = re.sub(r"-+", "-", n)
    n = n.replace("creative-commons", "cc")
    n = n.replace("attribution", "by")
    n = re.sub(r"share-?alike", "sa", n)
    n = re.sub(r"no-?derivs?(-?atives?)?", "nd", n)
    return re.sub(r"-+", "-", n)


def classify_license(raw: str | None) -> tuple[str, str]:
    """Return (state, note) for a license string as shown on a model site."""
    n = normalize(raw)
    if not n:
        return NEEDS_PERMISSION, "No license stated. All rights reserved by default; ask the creator."

    # Non-commercial anything is a hard block.
    if re.search(r"(^|-)nc(-|$)|non-?commercial|personal-?use|personal|noncom", n):
        return BLOCKED, "Non-commercial or personal-use license. Do not sell prints of this file."

    if re.search(r"exclusive-license|not-for-commercial|no-commercial|commercial-use.*prohibited|commercial-use.*not-allowed", n):
        return BLOCKED, "Platform-exclusive or explicitly no-commercial terms. Do not sell prints of this file."

    if re.search(r"standard-digital-file|sdfl|all-rights-reserved|editorial", n):
        return BLOCKED, "Standard/personal platform license. Commercial use needs the creator's separate license."

    if re.search(r"cc0|public-?domain|\bcc-?zero\b|^pd$", n):
        return COMMERCIAL_OK, "Public domain / CC0."

    if re.search(r"cc-?by-?nd|by-nd", n):
        return COMMERCIAL_OK_WITH_CONDITIONS, "CC BY-ND: attribution required; printing as-is is fine, do NOT modify the model."
    if re.search(r"cc-?by-?sa|by-sa", n):
        return COMMERCIAL_OK_WITH_CONDITIONS, "CC BY-SA: attribution required; any modified model must stay under the same license."
    if re.search(r"cc-?by|by-4|by-3|by-2", n):
        return COMMERCIAL_OK_WITH_CONDITIONS, "CC BY: attribution required in the listing."

    if re.search(r"commercial-?(use)?-?(ok|allowed|licen[sc]e|licensed)|\bmit\b|bsd|apache|gpl|lgpl", n):
        return COMMERCIAL_OK_WITH_CONDITIONS, "Permissive/commercial license: read the exact terms for attribution or share-alike duties."

    return NEEDS_PERMISSION, f"Unrecognized license {raw!r}. Treat as not sellable until the terms are confirmed."


def ip_flags(*texts: str | None) -> list[str]:
    """Return trademarked/character keywords found in the title, tags, or description."""
    blob = " ".join(t for t in texts if t).lower()
    hits = []
    for kw in IP_KEYWORDS:
        if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", blob):
            allow = _IP_ALLOW.get(kw, [])
            if any(a in blob for a in allow):
                continue
            hits.append(kw)
    return hits


def assess(license_raw: str | None, *text_fields: str | None) -> dict:
    """Full assessment. `route` tells the workflow where this STL goes next."""
    state, note = classify_license(license_raw)
    flags = ip_flags(*text_fields)
    route = "MODEL_FOUND"
    if flags:
        state = BLOCKED
        note = f"Third-party IP risk ({', '.join(flags)}). A creator's license cannot clear someone else's trademark/character. " + note
    if state in (BLOCKED, NEEDS_PERMISSION):
        route = "NEEDS_OWN_DESIGN"
    return {"license_state": state, "license_notes": note, "ip_flags": flags, "route": route}
