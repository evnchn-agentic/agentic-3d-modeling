"""Check selected SKILL.md claims (cradle, wall rays, winding, 0.10 changes, offset) against real geometry: ~/.venvs/cad/bin/python check_claims.py"""
import math, pathlib, re
import build123d, numpy as np, trimesh
from build123d import (Box, BuildPart, BuildSketch, Face, Plane, Polygon, Polyline, Pos, Sphere, Wire, extrude,
                       make_face, offset, scale)
from shapely.affinity import translate
from shapely.geometry import Point, box

text = (pathlib.Path(__file__).parent / "SKILL.md").read_text()
snippet = re.search(r"  ```python\n(  import math\n  def wrap_for.*?)  ```", text, re.S)
assert snippet, "SKILL.md no longer carries wrap_for()"
doc = {}
exec(re.sub(r"^  ", "", snippet[1], flags=re.M), doc)
wrap_for = doc["wrap_for"]


def overlap_on_lift(d, clearance, wrap):
    """Worst overlap (mm^2) between rod and trough while the rod is lifted straight out."""
    r, a = d / 2 + clearance, math.radians(wrap / 2 - 90)
    block = box(-3 * d, -3 * d, 3 * d, r * math.sin(a)) - Point(0, 0).buffer(r, 256)
    return max(translate(Point(0, 0).buffer(d / 2, 256), 0, y).intersection(block).area for y in np.linspace(0, 2 * d, 200))


# Cradle: 220 degrees is not a universal snap; wrap_for() is.
loose = re.search(r"same 220° with ([\d.]+) mm clearance lets a rod of Ø(\d+) or less lift straight out", text)
assert loose, "SKILL.md no longer says when 220 degrees fails"
clearance, limit = float(loose[1]), int(loose[2])
for d in (4, 8, limit):
    assert overlap_on_lift(d, clearance, 220) < 1e-6, f"220 deg unexpectedly holds a {d} mm rod"
assert overlap_on_lift(limit + 1, clearance, 220) > 1e-6, "the stated diameter limit is too low"
for d in (4, 8, 12, 34.1):
    for c in (0.2, 0.4, 0.5):
        w = wrap_for(d, c, 0.5)
        opening = 2 * (d / 2 + c) * math.cos(math.radians(w / 2 - 90))
        assert abs(d - opening - 0.5) < 1e-9 and overlap_on_lift(d, c, w) > 1e-3, (d, c, w)
examples = re.findall(r"`wrap_for\(([\d.]+), ([\d.]+), ([\d.]+)\)` → (\d+)°", text)
assert len(examples) == 2
for d, c, snap, stated in examples:
    assert round(wrap_for(float(d), float(c), float(snap))) == int(stated)

# Wall thickness: a ray started on the surface hits itself; the documented nudge fixes it.
nudge = re.search(r"`origin = point - normal \* ([\de.-]+)`", text)
assert nudge, "SKILL.md no longer says to start wall rays inside the surface"
shell = trimesh.boolean.difference([trimesh.creation.box((40, 30, 20)), trimesh.creation.box((36, 26, 16))], engine="manifold")
pts, faces = trimesh.sample.sample_surface(shell, 400, seed=0)
n = shell.face_normals[faces]
outer = (np.abs(np.abs(pts) - [20, 15, 10]) < 1e-6).any(axis=1)
pts, n = pts[outer], n[outer]


def wall(offset_mm):
    hit, ray, _ = shell.ray.intersects_location(pts - n * offset_mm, -n)
    first = np.full(len(pts), np.inf)
    np.minimum.at(first, ray, np.linalg.norm(hit - pts[ray], axis=1))
    return first


assert wall(0).max() < 1e-6
assert abs(wall(float(nudge[1])).min() - 2) < 1e-3 and abs(np.median(wall(float(nudge[1]))) - 2) < 1e-3

# Winding: clockwise extrudes down in algebra mode, up in builder mode.
assert re.search(r"in \*\*algebra mode\*\* .{0,60}\*\*clockwise\*\*-wound `Polygon` normals \*\*−Z\*\*", text)
cw = [(0, 0), (0, 10), (10, 10), (10, 0)]
assert extrude(Face(Wire.make_polygon(cw)), 5).bounding_box().max.Z < 1e-6
assert extrude(make_face(Polyline(*cw, close=True)), 5).bounding_box().min.Z > -1e-6
assert extrude(Polygon(*cw, align=None), 5).bounding_box().max.Z < 1e-6
block = Pos(5, 5, 2.5) * Box(20, 20, 5)
assert abs((block - extrude(Polygon(*cw, align=None), 5)).volume - block.volume) < 1e-6
with BuildPart() as part:
    with BuildSketch(Plane.XY):
        Polygon(*cw, align=None)
    extrude(amount=5)
assert part.part.bounding_box().min.Z > -1e-6

# Changed since build123d 0.10: polygons stay where they are drawn, and cutting goes on after a cut splits the solid.
drawn = Polygon((-20, 14), (-20, 32), (-37, 32)).bounding_box()
assert abs(drawn.min.X + 37) < 1e-6 and abs(drawn.min.Y - 14) < 1e-6, "Polygon re-centres its points again"
bar = Box(10, 10, 10) + Pos(0, 0, 5) * Box(10, 10, 10)
bar -= Box(2, 20, 40)
bar -= Pos(4, 0, 0) * Box(4, 4, 40)
assert abs(sum(s.volume for s in bar.solids()) - 1020) < 1e-6, "a cut after a split was lost"

# Offset: fine on a sphere, fails once it is squashed.
assert offset(Sphere(10), 1).volume > Sphere(10).volume
try:
    offset(scale(Sphere(10), (1, 1, 0.5)), 1)
except RuntimeError:
    pass
else:
    raise AssertionError("offset of a squashed sphere now works; update SKILL.md")
print("checked claims hold on build123d", build123d.__version__, "trimesh", trimesh.__version__)
