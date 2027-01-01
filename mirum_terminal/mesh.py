"""Triangles for a solid, no further from it than was asked for.

CadQuery's ``tessellate`` hands its tolerance to the CAD kernel as a share of the length of each edge, not as millimetres: a wall of
3.4 mm on a long curved part came out 3.5 mm off, so that its inside ran through its outside. Here the tolerance is in millimetres.
"""
from __future__ import annotations


def triangles(shape, off: float, turn: float):
    """``(points, faces)`` as arrays, for a CadQuery shape: at most ``off`` mm from it, and ``turn`` rad from one triangle to the next."""
    import numpy as np
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    BRepMesh_IncrementalMesh(shape.wrapped, off, False, turn, False)
    points, faces = shape.tessellate(1e9, turn)  # takes the triangles that are there
    return np.array([p.toTuple() for p in points]), np.array(faces)
