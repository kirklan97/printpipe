"""Product image sourcing for the Lister (STUB).

You asked for generated or found photos. Ranked by how safe/honest they are:

  1. RENDER from the actual model (best for own designs and licensed STLs).
     Use trimesh/pyrender/Blender headless to render the real geometry in the
     filament colors you will ship. Always accurate.
  2. YOUR OWN TEST-PRINT PHOTO. The test print is mandatory anyway; a phone
     photo of the real item is the most trustworthy image and converts best.
  3. AI-GENERATED lifestyle/context images (item on a desk, in a kitchen).
     Needs an image-generation API key. Use for scenes only: the product
     itself in the image must match the real print. Etsy requires disclosure
     of AI-generated imagery; Amazon requires main images to be a true
     representation of the product.
  4. FOUND images from the web ONLY if the license allows reuse (CC0/CC BY with
     attribution). Never lift the original model creator's or competitors'
     photos: a model license covers the STL, not their photographs.

Contract
  build_image_set(candidate, out_dir) -> list[ImageRef]
  Each ImageRef records: path, kind ("render"|"photo"|"ai_scene"|"licensed"),
  and attribution/disclosure text. The Lister must include that text in the
  listing, and a human approves the final set (LISTING_DRAFTED -> LISTING_APPROVED).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ImageRef:
    path: str
    kind: str
    disclosure: str = ""


def build_image_set(candidate: dict, out_dir: str) -> list[ImageRef]:
    raise NotImplementedError("Image sourcing is not implemented yet")
