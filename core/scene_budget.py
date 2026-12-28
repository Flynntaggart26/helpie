"""Resource limits for declarative, locally rendered 3D scenes."""
from __future__ import annotations


def fits(parts: int, labels: int, vertices: int) -> bool:
    """Check counts without modifying the scene or accepting booleans."""
    return (all(type(n) is int for n in (parts, labels, vertices))
            and 1 <= parts <= 64 and 0 <= labels <= 16 and 0 <= vertices <= 4096)


# Conservative unique-vertex counts for the meshes in ui/note-3d.js.
VERTICES = {"ellipsoid": 262, "box": 8, "cone": 21, "fin": 6,
            "cylinder": 40, "torus": 160, "pyramid": 5}
