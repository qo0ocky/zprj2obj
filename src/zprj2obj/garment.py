"""High-level extraction of 3D garment patterns, UVs, fabrics, and buttons from parsed .pac trees."""

from __future__ import annotations

import io
import math
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from .pac import GarmentArchive, open_garment_archive, open_garment_file

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Tri = tuple[int, int, int]


@dataclass
class FabricMaterial:
    index: int
    name: str
    diffuse_texture: str | None = None
    opacity_texture: str | None = None
    normal_texture: str | None = None
    preset: str | None = None
    physical: dict[str, Any] = field(default_factory=dict)
    look: dict[str, Any] = field(default_factory=dict)  # only what the file holds, see _look()


@dataclass
class PatternMesh:
    index: int
    name: str
    fabric_index: int
    visible: bool
    archived: bool
    flipped: bool
    layer: int
    thickness_mm: float
    vertices_mm: list[Vec3]
    uvs_atlas: list[Vec2]
    uvs_pattern_mm: list[Vec2]
    triangles: list[Tri]


@dataclass
class ButtonMesh:
    index: int
    name: str
    style_index: int
    vertices_mm: list[Vec3]
    uvs: list[Vec2]
    triangles: list[Tri]


@dataclass
class Garment:
    source_name: str
    pac_name: str
    patterns: list[PatternMesh] = field(default_factory=list)
    buttons: list[ButtonMesh] = field(default_factory=list)
    fabrics: list[FabricMaterial] = field(default_factory=list)
    embedded_files: dict[str, bytes] = field(default_factory=dict)

    def summary(self, include_hidden: bool = False) -> dict[str, Any]:
        pats = [p for p in self.patterns if include_hidden or (p.visible and not p.archived)]
        tot_v = sum(len(p.vertices_mm) for p in pats)
        tot_t = sum(len(p.triangles) for p in pats)
        btn_v = sum(len(b.vertices_mm) for b in self.buttons)
        btn_t = sum(len(b.triangles) for b in self.buttons)
        all_pts = [v for p in pats for v in p.vertices_mm]
        if all_pts:
            xs = [v[0] for v in all_pts]
            ys = [v[1] for v in all_pts]
            zs = [v[2] for v in all_pts]
            bbox_mm = {
                "min": [round(min(xs), 2), round(min(ys), 2), round(min(zs), 2)],
                "max": [round(max(xs), 2), round(max(ys), 2), round(max(zs), 2)],
            }
        else:
            bbox_mm = None
        all_uv = [uv for p in pats for uv in p.uvs_atlas]
        if all_uv:
            us = [u[0] for u in all_uv]
            vs = [u[1] for u in all_uv]
            uv_range = {
                "u": [round(min(us), 4), round(max(us), 4)],
                "v": [round(min(vs), 4), round(max(vs), 4)],
            }
        else:
            uv_range = None
        return {
            "source": self.source_name,
            "pac": self.pac_name,
            "patterns_total": len(self.patterns),
            "patterns_visible": len(pats),
            "vertices": tot_v,
            "triangles": tot_t,
            "buttons": len(self.buttons),
            "button_vertices": btn_v,
            "button_triangles": btn_t,
            "fabrics": [
                {
                    "index": f.index,
                    "name": f.name,
                    "base_color": f.look.get("base_color"),
                    "opacity": f.look.get("opacity"),
                    "diffuse_texture": f.diffuse_texture,
                    "opacity_texture": f.opacity_texture,
                    "normal_texture": f.normal_texture,
                }
                for f in self.fabrics
            ],
            "bbox_mm": bbox_mm,
            "uv_atlas_range": uv_range,
        }


def _as_str(v: Any, default: str = "") -> str:
    if isinstance(v, bytes):
        return v.decode("utf-8", errors="replace")
    if isinstance(v, str):
        return v
    return default


def without_folder(name: str) -> str:
    """Cut the folder from an absolute Windows or POSIX path, so that outputs never name somebody's folders. Other names stay."""
    return PureWindowsPath(name).name if re.match(r"[A-Za-z]:[\\/]|[\\/]", name) else name


def _shortest(v: float) -> float:
    """0.0003 in place of 0.0003000000142492354: the shortest number that is the same 32-bit float."""
    for digits in range(6, 10):
        short = float(f"{v:.{digits}g}")
        try:
            if struct.pack("<f", short) == struct.pack("<f", v):
                return short
        except OverflowError:
            break
    return v


def _numbers(tree: dict[str, Any]) -> dict[str, Any]:
    """The finite numbers of a parsed map, nested maps included. Text and binary data are left out."""
    out: dict[str, Any] = {}
    for key, v in tree.items():
        if isinstance(v, dict):
            out[key] = _numbers(v)
        elif isinstance(v, (bool, int)):
            out[key] = v
        elif isinstance(v, float) and math.isfinite(v):
            out[key] = _shortest(v)
    return out


def _look(material: dict[str, Any]) -> dict[str, Any]:
    """Color, opacity and gloss of a face material, as far as the file holds them. Nothing is filled in for what is missing."""
    out: dict[str, Any] = {}
    base = material.get("mapBaseColor")
    color = base.get("v4Color") if isinstance(base, dict) else None
    if isinstance(color, tuple) and len(color) == 4 and all(map(math.isfinite, color)):
        out["base_color"] = [_shortest(c) for c in color[:3]]
        out["opacity"] = _shortest(color[3])
    for key, name in (("fGlossiness", "glossiness"), ("fReflectionIntensity", "reflection_intensity"), ("fMetalness", "metalness"), ("fShininess", "shininess")):
        v = material.get(key)
        if isinstance(v, float) and math.isfinite(v):
            out[name] = _shortest(v)
    specular = material.get("v4Specular")
    if isinstance(specular, tuple) and len(specular) == 4 and all(map(math.isfinite, specular)):
        out["specular_color"] = [_shortest(c) for c in specular[:3]]
    return out


def _sanitize_name(name: str, fallback: str) -> str:
    s = re.sub(r"[^\w.\-]+", "_", without_folder(name.strip()))
    return s or fallback


def _extract_fabrics(root: dict[str, Any], embedded_files: dict[str, bytes]) -> list[FabricMaterial]:
    raw_fabrics = root.get("listFabric") or []
    embedded_lookup = {Path(k).name.lower(): k for k in embedded_files}
    out: list[FabricMaterial] = []
    used_names: dict[str, int] = {}

    for idx, fab in enumerate(raw_fabrics):
        if not isinstance(fab, dict):
            continue
        raw_name = _as_str(fab.get("qsNameUTF8")) or _as_str(fab.get("qsName")) or f"Fabric_{idx}"
        clean = _sanitize_name(raw_name, f"Fabric_{idx}")
        if clean in used_names:
            used_names[clean] += 1
            unique_name = f"{clean}_{used_names[clean]}"
        else:
            used_names[clean] = 0
            unique_name = clean

        # Active face material: prefer mapMaterial2D, fall back to active colorway in mapColorwayInfo.
        face_mats: list[Any] = []
        mat2d = fab.get("mapMaterial2D")
        if isinstance(mat2d, dict):
            face_mats = mat2d.get("listFaceMaterial") or []
        if not face_mats:
            cw_info = fab.get("mapColorwayInfo")
            if isinstance(cw_info, dict):
                cws = cw_info.get("listColorwayInfo") or []
                cw_idx = int(cw_info.get("uiCurrentCoordinationIndex", 0) or 0)
                if cws:
                    cw = cws[cw_idx] if 0 <= cw_idx < len(cws) else cws[0]
                    if isinstance(cw, dict):
                        face_mats = cw.get("listFaceMaterial") or []

        look: dict[str, Any] = {}
        diff_tex = None
        opac_tex = None
        norm_tex = None

        if face_mats and isinstance(face_mats[0], dict):
            fm = face_mats[0]
            look = _look(fm)

            for tex in fm.get("listTexture") or []:
                if not isinstance(tex, dict):
                    continue
                fname = _as_str(tex.get("qsFileNameUTF8")) or _as_str(tex.get("qsFileName"))
                if not fname:
                    continue
                resolved = embedded_lookup.get(Path(fname).name.lower())
                if not resolved:
                    continue
                en_type = tex.get("enType")
                lname = resolved.lower()
                if en_type == 21 or "opacity" in lname or "alpha" in lname:
                    opac_tex = resolved
                elif en_type in (2, 3, 4) or "nrm" in lname or "normal" in lname or "bump" in lname:
                    norm_tex = resolved
                elif diff_tex is None:
                    diff_tex = resolved

        physical = fab.get("mapPhysical")
        physical = physical if isinstance(physical, dict) else {}
        preset = _as_str(physical.get("qsPhysicalPropertyNameUTF8")) or _as_str(physical.get("qsPhysicalPropertyName"))

        out.append(
            FabricMaterial(
                index=idx,
                name=unique_name,
                diffuse_texture=diff_tex,
                opacity_texture=opac_tex,
                normal_texture=norm_tex,
                preset=without_folder(preset) or None,
                physical=_numbers(physical),
                look=look,
            )
        )
    return out


def _apply_m3(m3: tuple[float, ...], x: float, y: float) -> Vec2:
    # Column-major 3x3 affine matrix stored as 9 floats:
    # col0=(m0,m1,m2), col1=(m3,m4,m5), col2=(m6,m7,m8)
    u = m3[0] * x + m3[3] * y + m3[6]
    v = m3[1] * x + m3[4] * y + m3[7]
    return (u, v)


def _invert_m3_affine(m3: tuple[float, ...]) -> tuple[float, ...]:
    a, b, _, c, d, _, tx, ty, _ = m3
    det = a * d - b * c
    if abs(det) < 1e-12:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    ia = d / det
    ib = -b / det
    ic = -c / det
    id_ = a / det
    itx = -(ia * tx + ic * ty)
    ity = -(ib * tx + id_ * ty)
    return (ia, ib, 0.0, ic, id_, 0.0, itx, ity, 1.0)


def _mul_m3(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    out = [0.0] * 9
    for col in range(3):
        for row in range(3):
            out[col * 3 + row] = sum(a[k * 3 + row] * b[col * 3 + k] for k in range(3))
    return tuple(out)


def _apply_m4(m4: tuple[float, ...], x: float, y: float, z: float) -> Vec3:
    # Column-major 4x4 affine matrix stored as 16 floats:
    # col0=m[0..3], col1=m[4..7], col2=m[8..11], col3=m[12..15]
    nx = m4[0] * x + m4[4] * y + m4[8] * z + m4[12]
    ny = m4[1] * x + m4[5] * y + m4[9] * z + m4[13]
    nz = m4[2] * x + m4[6] * y + m4[10] * z + m4[14]
    return (nx, ny, nz)


def _parse_embedded_btn_obj(btn_bytes: bytes) -> tuple[list[Vec3], list[Vec2], list[Tri]] | None:
    if not zipfile.is_zipfile(io.BytesIO(btn_bytes)):
        return None
    with zipfile.ZipFile(io.BytesIO(btn_bytes)) as zb:
        obj_names = [n for n in zb.namelist() if n.lower().endswith(".obj")]
        if not obj_names:
            return None
        text = zb.read(obj_names[0]).decode("utf-8", errors="replace")

    verts: list[Vec3] = []
    uvs: list[Vec2] = []
    tris: list[Tri] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("vt "):
            parts = line.split()
            if len(parts) >= 3:
                uvs.append((float(parts[1]), float(parts[2])))
        elif line.startswith("f "):
            toks = line.split()[1:]
            idxs: list[int] = []
            for tok in toks:
                vi_str = tok.split("/")[0]
                if not vi_str:
                    continue
                vi = int(vi_str)
                idxs.append(vi - 1 if vi > 0 else len(verts) + vi)
            for k in range(1, len(idxs) - 1):
                tris.append((idxs[0], idxs[k], idxs[k + 1]))

    if not verts or not tris:
        return None
    # Match uv count to vertex count simply if unavailable.
    if len(uvs) != len(verts):
        uvs = [(0.0, 0.0)] * len(verts)
    return verts, uvs, tris


def _extract_buttons(
    root: dict[str, Any],
    patterns_raw: list[Any],
    pac_name: str,
    embedded_files: dict[str, bytes],
) -> list[ButtonMesh]:
    pac_stem = Path(pac_name).stem
    btn_cache: dict[int, tuple[list[Vec3], list[Vec2], list[Tri]] | None] = {}
    btn_files_by_idx: dict[int, bytes] = {}
    for fname, raw in embedded_files.items():
        if not fname.lower().endswith(".btn"):
            continue
        m = re.search(r"_(\d+)\.btn$", fname, re.I)
        if m:
            btn_files_by_idx[int(m.group(1))] = raw
        elif fname.lower() == f"{pac_stem.lower()}.btn":
            btn_files_by_idx[0] = raw

    out: list[ButtonMesh] = []
    for idx, pat in enumerate(patterns_raw):
        if not isinstance(pat, dict) or pat.get("uiPatternType") != 3:
            continue
        style_idx = int(pat.get("uiButtonHeadStyleIndex", 0) or 0)
        if style_idx not in btn_cache:
            raw_btn = btn_files_by_idx.get(style_idx)
            btn_cache[style_idx] = _parse_embedded_btn_obj(raw_btn) if raw_btn else None
        parsed = btn_cache[style_idx]
        if parsed is None:
            continue
        base_verts, base_uvs, base_tris = parsed
        m4 = pat.get("m4OffsetMatrix")
        if not (isinstance(m4, tuple) and len(m4) == 16):
            continue

        # Check button scale against collision hull baPosition3D when present:
        # CLO .btn OBJ meshes are authored in unit/mm space and scaled by m4OffsetMatrix.
        transformed = [_apply_m4(m4, x, y, z) for x, y, z in base_verts]

        # Sanity check against baPosition3D extent if available (guards against cm/m unit variants).
        pos3d = pat.get("baPosition3D")
        if isinstance(pos3d, bytes) and len(pos3d) >= 12:
            hull = [struct.unpack_from("<3f", pos3d, i) for i in range(0, len(pos3d), 12)]
            hx = max(p[0] for p in hull) - min(p[0] for p in hull)
            hy = max(p[1] for p in hull) - min(p[1] for p in hull)
            hz = max(p[2] for p in hull) - min(p[2] for p in hull)
            hull_diag = math.sqrt(hx * hx + hy * hy + hz * hz)
            tx = max(p[0] for p in transformed) - min(p[0] for p in transformed)
            ty = max(p[1] for p in transformed) - min(p[1] for p in transformed)
            tz = max(p[2] for p in transformed) - min(p[2] for p in transformed)
            btn_diag = math.sqrt(tx * tx + ty * ty + tz * tz)
            if hull_diag > 1e-3 and btn_diag > 1e-3:
                ratio = btn_diag / hull_diag
                # If .btn OBJ was authored in mm while m4 already scales to mm (ratio ~ 10x or 1000x),
                # normalize around the m4 translation pivot.
                if ratio > 5.0 or ratio < 0.2:
                    cx, cy, cz = m4[12], m4[13], m4[14]
                    inv = hull_diag / btn_diag
                    transformed = [
                        (cx + (x - cx) * inv, cy + (y - cy) * inv, cz + (z - cz) * inv)
                        for x, y, z in transformed
                    ]

        name = _sanitize_name(
            _as_str(pat.get("qsNameUTF8")) or _as_str(pat.get("qsName")) or f"Button_{idx}",
            f"Button_{idx}",
        )
        out.append(
            ButtonMesh(
                index=idx,
                name=name,
                style_index=style_idx,
                vertices_mm=transformed,
                uvs=list(base_uvs),
                triangles=list(base_tris),
            )
        )
    return out


def extract_garment(archive: GarmentArchive) -> Garment:
    """Extract high-level patterns, fabrics, and buttons from a parsed GarmentArchive."""
    root = archive.pac_root
    fabrics = _extract_fabrics(root, archive.embedded_files)

    pe = root.get("mapPatternEditor")
    if not isinstance(pe, dict):
        raise ValueError("Missing mapPatternEditor in .pac root")
    plist_map = pe.get("mapPatternList")
    if not isinstance(plist_map, dict):
        raise ValueError("Missing mapPatternList in mapPatternEditor")
    patterns_raw = plist_map.get("listPattern") or []

    patterns: list[PatternMesh] = []
    used_pat_names: dict[str, int] = {}

    for idx, pat in enumerate(patterns_raw):
        if not isinstance(pat, dict):
            continue
        fs = pat.get("mapFabricShape2D")
        if not isinstance(fs, dict):
            continue
        mesh2d = fs.get("mapMesh2D")
        if not isinstance(mesh2d, dict):
            continue

        nv = int(mesh2d.get("uiVertexCount2D", 0) or 0)
        nt = int(mesh2d.get("uiTriangleCount", 0) or 0)
        pos3d = pat.get("baPosition3D")
        ba_tri = mesh2d.get("baTri")
        ba_tex = mesh2d.get("baTex")
        ba_rest = mesh2d.get("baRest")
        if not (isinstance(pos3d, bytes) and isinstance(ba_tri, bytes) and nv > 0 and nt > 0):
            continue
        if len(pos3d) != nv * 12:
            raise ValueError(
                f"Pattern {idx} baPosition3D size {len(pos3d)} != uiVertexCount2D*12 ({nv * 12})"
            )
        if len(ba_tri) != nt * 12:
            raise ValueError(
                f"Pattern {idx} baTri size {len(ba_tri)} != uiTriangleCount*12 ({nt * 12})"
            )

        verts = [struct.unpack_from("<3f", pos3d, i * 12) for i in range(nv)]
        flipped = bool(pat.get("bNormalFlippedPattern", False))
        tris: list[Tri] = []
        for i in range(nt):
            a, b, c = struct.unpack_from("<3I", ba_tri, i * 12)
            if a >= nv or b >= nv or c >= nv:
                raise ValueError(f"Pattern {idx} triangle {i} index out of range ({a},{b},{c} >= {nv})")
            tris.append((a, c, b) if flipped else (a, b, c))

        m3_ltouv = fs.get("m3LtoUV")
        has_m3 = isinstance(m3_ltouv, tuple) and len(m3_ltouv) == 9
        shape2d = pat.get("mapShape2D")
        t2d = None
        if isinstance(shape2d, dict):
            tf2d = shape2d.get("mapTransformer2D")
            if isinstance(tf2d, dict) and isinstance(tf2d.get("m3Matrix"), tuple) and len(tf2d["m3Matrix"]) == 9:
                t2d = tf2d["m3Matrix"]

        has_rest = isinstance(ba_rest, bytes) and len(ba_rest) == nv * 8
        has_tex = isinstance(ba_tex, bytes) and len(ba_tex) == nv * 8

        if has_rest:
            uvs_pattern_mm = [struct.unpack_from("<2f", ba_rest, i * 8) for i in range(nv)]
        elif has_tex:
            uvs_pattern_mm = [struct.unpack_from("<2f", ba_tex, i * 8) for i in range(nv)]
        else:
            uvs_pattern_mm = [(0.0, 0.0)] * nv

        # Exact CLO UV Editor transform: p_local = inv(T_2D) @ baRest, p_uv = (m3LtoUV @ p_local) / 1000.0
        if has_m3 and has_rest and t2d is not None:
            m_world_to_uv = _mul_m3(m3_ltouv, _invert_m3_affine(t2d))
            uvs_atlas = [
                (_apply_m3(m_world_to_uv, u, v)[0] / 1000.0, _apply_m3(m_world_to_uv, u, v)[1] / 1000.0)
                for u, v in uvs_pattern_mm
            ]
        elif has_m3 and has_tex:
            raw_tex = [struct.unpack_from("<2f", ba_tex, i * 8) for i in range(nv)]
            uvs_atlas = [
                (_apply_m3(m3_ltouv, u, v)[0] / 1000.0, _apply_m3(m3_ltouv, u, v)[1] / 1000.0)
                for u, v in raw_tex
            ]
        else:
            uvs_atlas = [(u / 1000.0, v / 1000.0) for u, v in uvs_pattern_mm]

        elem = fs.get("mapElement") if isinstance(fs.get("mapElement"), dict) else pat.get("mapElement")
        raw_name = ""
        if isinstance(elem, dict):
            raw_name = _as_str(elem.get("qsNameUTF8")) or _as_str(elem.get("qsName"))
        if not raw_name:
            raw_name = _as_str(pat.get("qsNameUTF8")) or _as_str(pat.get("qsName")) or f"Pattern_{idx}"
        clean = _sanitize_name(raw_name, f"Pattern_{idx}")
        if clean in used_pat_names:
            used_pat_names[clean] += 1
            unique_name = f"{clean}_{used_pat_names[clean]}"
        else:
            used_pat_names[clean] = 0
            unique_name = clean

        dyn = pat.get("mapPatternDynamics") if isinstance(pat.get("mapPatternDynamics"), dict) else {}
        layer = int(dyn.get("iLayer", 0) or 0)
        thickness_mm = float(pat.get("fAdditionalRenderingThickness", 0.0) or 0.0)
        vis3d = bool(pat.get("bVisible3D", True)) and bool(pat.get("bPatternVisible3D", True))
        archived = bool(pat.get("bArchive", False))
        fab_idx = int(fs.get("iFabricIndex", 0) or 0)

        patterns.append(
            PatternMesh(
                index=idx,
                name=unique_name,
                fabric_index=fab_idx,
                visible=vis3d,
                archived=archived,
                flipped=flipped,
                layer=layer,
                thickness_mm=thickness_mm,
                vertices_mm=verts,
                uvs_atlas=uvs_atlas,
                uvs_pattern_mm=uvs_pattern_mm,
                triangles=tris,
            )
        )

    buttons = _extract_buttons(root, patterns_raw, archive.pac_name, archive.embedded_files)
    return Garment(
        source_name=archive.source_name,
        pac_name=archive.pac_name,
        patterns=patterns,
        buttons=buttons,
        fabrics=fabrics,
        embedded_files=archive.embedded_files,
    )


def load_garment_bytes(data: bytes, source_name: str = "<memory>") -> Garment:
    """Load a Garment directly from in-memory .zprj / .zpac / .pac bytes."""
    return extract_garment(open_garment_archive(data, source_name=source_name))


def load_garment(path: str | Path) -> Garment:
    """Load a Garment from a .zprj, .zpac, or .pac file on disk."""
    return extract_garment(open_garment_file(path))
