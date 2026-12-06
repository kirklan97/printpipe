"""Original parametric designs (own work, so they qualify as 'seller's original design' for Etsy).

Run:  python3 designs/make_designs.py        (needs: pip install trimesh manifold3d numpy matplotlib)
Outputs STL + preview PNG + report.json into designs/out/.

All dimensions are millimetres. Edit PARAMS to resize. Estimates of filament and time are
rough (solid-volume upper bound, fixed flow rate): replace them with your slicer's numbers.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import trimesh
from manifold3d import CrossSection, Manifold

OUT = Path(__file__).resolve().parent / "out"
PLA_DENSITY = 1.24          # g/cm^3
FLOW_MM3_PER_S = 7.0        # crude average volumetric rate; real prints vary a lot

PARAMS = {
    "divider": dict(length_long=150.0, length_cross=100.0, height=50.0, thickness=2.4, clearance=0.3, cuts_long=2, cuts_cross=1),
    "hook": dict(width=20.0, wall=6.0, r_in=14.0, stem=25.0, flange=6.0, flange_len=46.0, tip=10.0, screw_d=4.2, head_d=8.5),
    "planter": dict(r_bottom=35.0, r_top=50.0, height=80.0, wall=2.5, floor=3.0, holes=5, hole_d=5.0, saucer_r=60.0, saucer_h=14.0),
}


def cyl(h, r, seg=64):
    return Manifold.cylinder(h, r, r, seg)


def box(x, y, z):
    return Manifold.cube((x, y, z))


# --------------------------------------------------------------------------- A. egg-crate drawer dividers
def divider_kit(p):
    L1, L2, H, t, c = p["length_long"], p["length_cross"], p["height"], p["thickness"], p["clearance"]
    slot = t + c

    def panel(length, cuts, from_top):
        m = box(length, t, H)
        # evenly spaced slots, half the panel height deep
        for i in range(cuts):
            x = length * (i + 1) / (cuts + 1) - slot / 2
            z0 = H / 2 if from_top else 0.0
            m = m - box(slot, t + 2, H / 2 + 0.01).translate((x, -1, z0 - (0.005 if from_top else 0)))
        return m

    # cuts are placed where the other panel crosses
    return {
        "divider_long": panel(L1, p["cuts_long"], from_top=True),
        "divider_cross": panel(L2, p["cuts_cross"], from_top=False),
    }


# --------------------------------------------------------------------------- B. under-desk headphone hook
def headphone_hook(p):
    W, w, ri, stem, fl, fl_len, tip = p["width"], p["wall"], p["r_in"], p["stem"], p["flange"], p["flange_len"], p["tip"]
    ro = ri + w
    cx, cy = w + ri, ro                      # ring centre (profile plane = XY, extruded along Z)
    top = cy + stem + fl                     # y of the desk-side face
    ring = cyl(W, ro) - cyl(W, ri)
    ring = ring ^ box(2 * ro + 2, ro + 1, W).translate((-ro - 1, -ro - 1, 0))   # keep lower half
    ring = ring.translate((cx, cy, 0))
    stem_b = box(w, stem + fl, W).translate((0, cy, 0))
    tip_b = box(w, tip, W).translate((cx + ri, cy, 0))
    flange = box(fl_len, fl, W).translate((0, top - fl, 0))
    m = ring + stem_b + tip_b + flange
    # two countersunk screw holes through the flange (axis along Y)
    for hx in (w + 6.0, fl_len - 8.0):
        shaft = cyl(fl + 2, p["screw_d"] / 2, 32).rotate((-90, 0, 0)).translate((hx, top - fl - 1, W / 2))
        cone = Manifold.cylinder(p["head_d"] / 2 - p["screw_d"] / 2 + 0.01, p["head_d"] / 2, p["screw_d"] / 2, 32).rotate((-90, 0, 0)) \
            .translate((hx, top - fl, W / 2))
        m = m - shaft - cone
    return {"headphone_hook": m}


# --------------------------------------------------------------------------- C. planter with drainage + saucer
def planter(p):
    rb, rt, H, wall, fl = p["r_bottom"], p["r_top"], p["height"], p["wall"], p["floor"]
    slope = (rt - rb) / H
    inner_bottom = rb + slope * fl - wall
    outer = [(0, 0), (rb, 0), (rt, H), (rt - wall, H), (inner_bottom, fl), (0, fl)]
    pot = Manifold.revolve(CrossSection([np.array(outer, dtype=float)]), 96)
    for i in range(p["holes"]):
        a = 2 * math.pi * i / p["holes"]
        r = min(inner_bottom * 0.55, rb * 0.55)
        pot = pot - cyl(fl + 2, p["hole_d"] / 2, 24).translate((r * math.cos(a), r * math.sin(a), -1))
    sr, sh = p["saucer_r"], p["saucer_h"]
    saucer_poly = [(0, 0), (sr - 8, 0), (sr, sh), (sr - 2.4, sh), (sr - 10.4, 2.5), (0, 2.5)]
    saucer = Manifold.revolve(CrossSection([np.array(saucer_poly, dtype=float)]), 96)
    for i in range(4):  # small standoffs so the pot never sits flat in the water
        a = math.pi / 4 + i * math.pi / 2
        saucer = saucer + cyl(2.0, 3.0, 24).translate((24 * math.cos(a), 24 * math.sin(a), 2.4))
    return {"planter_pot": pot, "planter_saucer": saucer}


# --------------------------------------------------------------------------- export, validate, preview
def to_trimesh(m: Manifold) -> trimesh.Trimesh:
    mesh = m.to_mesh()
    return trimesh.Trimesh(vertices=np.asarray(mesh.vert_properties)[:, :3], faces=np.asarray(mesh.tri_verts), process=True)


def preview(mesh: trimesh.Trimesh, path: Path, title: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    tris = mesh.triangles
    n = mesh.face_normals
    light = np.array([0.4, -0.6, 0.7]); light /= np.linalg.norm(light)
    shade = np.clip(n @ light, 0, 1) * 0.65 + 0.3
    colors = np.stack([shade * 0.25, shade * 0.55, shade * 0.9, np.ones_like(shade)], axis=1)
    fig = plt.figure(figsize=(6, 5), dpi=130)
    ax = fig.add_subplot(111, projection="3d")
    ax.add_collection3d(Poly3DCollection(tris, facecolors=colors, edgecolors="none"))
    lo, hi = mesh.bounds
    c, r = (lo + hi) / 2, (hi - lo).max() / 2
    ax.set_xlim(c[0] - r, c[0] + r); ax.set_ylim(c[1] - r, c[1] + r); ax.set_zlim(c[2] - r, c[2] + r)
    ax.set_box_aspect((1, 1, 1)); ax.view_init(elev=24, azim=-58); ax.set_axis_off()
    ax.set_title(title, fontsize=10)
    fig.savefig(path, bbox_inches="tight"); plt.close(fig)


def main():
    OUT.mkdir(exist_ok=True)
    report = {}
    parts = {}
    parts.update(divider_kit(PARAMS["divider"]))
    parts.update(headphone_hook(PARAMS["hook"]))
    parts.update(planter(PARAMS["planter"]))
    ok = True
    for name, m in parts.items():
        mesh = to_trimesh(m)
        vol_cm3 = mesh.volume / 1000.0
        info = {
            "watertight": bool(mesh.is_watertight),
            "winding_consistent": bool(mesh.is_winding_consistent),
            "size_mm": [round(float(x), 1) for x in mesh.extents],
            "volume_cm3": round(vol_cm3, 2),
            "est_grams_solid_upper_bound": round(vol_cm3 * PLA_DENSITY, 1),
            "est_print_hours_rough": round(mesh.volume / FLOW_MM3_PER_S / 3600, 2),
        }
        ok &= info["watertight"] and info["winding_consistent"] and vol_cm3 > 0
        mesh.export(OUT / f"{name}.stl")
        preview(mesh, OUT / f"{name}.png", name)
        report[name] = info
    (OUT / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
