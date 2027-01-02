"""Physical properties and look of the fabrics as JSON, for cloth simulation and rendering in other programs."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from .garment import FabricMaterial, PatternMesh

# Key in the garment file, its unit there, name and factor of the SI value.
_KNOWN = (
    ("fSuK", "g/s^2", "stretch_stiffness_u_n_per_m", 1e-3),
    ("fSvK", "g/s^2", "stretch_stiffness_v_n_per_m", 1e-3),
    ("fHK", "g/s^2", "shear_stiffness_n_per_m", 1e-3),
    ("fBuK", "g*mm^2/(s^2*rad)", "bending_stiffness_u_n_m", 1e-9),
    ("fBvK", "g*mm^2/(s^2*rad)", "bending_stiffness_v_n_m", 1e-9),
    ("fDensity", "g/mm^2", "areal_density_kg_per_m2", 1e3),
    ("fThickness", "mm", "thickness_m", 1e-3),
    ("fFriction", "1", "friction_coefficient", 1.0),
)


def fabric_json(fabrics: list[FabricMaterial], patterns: Iterable[PatternMesh], source: str) -> str:
    """One entry for each fabric. "name" is the material name in the OBJ and MTL files."""
    users: dict[int, list[str]] = {}
    for p in patterns:
        users.setdefault(p.fabric_index, []).append(p.name)
    doc: dict[str, Any] = {
        "format": "zprj2obj.fabric",
        "version": 1,
        "source": source,
        "raw_units": {key: unit for key, unit, _, _ in _KNOWN},
        "fabrics": [
            {
                "index": f.index,
                "name": f.name,
                "preset": f.preset,
                "patterns": users.get(f.index, []),
                "si": {name: float(f"{f.physical[key] * factor:.7g}") for key, _, name, factor in _KNOWN if key in f.physical},
                "raw": f.physical,
                "look": f.look,
            }
            for f in fabrics
        ],
    }
    return json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
