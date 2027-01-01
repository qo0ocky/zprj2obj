"""Unit tests for zprj2obj using synthetic CLO .pac / .zpac / .zprj payloads."""

from __future__ import annotations

import io
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from zprj2obj import load_garment_bytes, parse_pac, write_obj


def _pack_map(entries: list[tuple[str, int, bytes]]) -> bytes:
    n = len(entries)
    key_bytes = [k.encode("utf-8") for k, _, _ in entries]
    header = bytearray([n])
    header.extend(len(kb) for kb in key_bytes)
    header.extend(vt for _, vt, _ in entries)
    for _, _, vb in entries:
        header += struct.pack("<I", len(vb))
    for kb, (_, _, vb) in zip(key_bytes, entries):
        header += kb + vb
    return bytes(header)


def _pack_var_list(elem_type: int, items: list[bytes]) -> bytes:
    buf = bytearray(struct.pack("<I", len(items)))
    buf.append(elem_type)
    for it in items:
        buf += struct.pack("<I", len(it))
    for it in items:
        buf += it
    return bytes(buf)


def _make_synthetic_zprj(flipped: bool = False) -> bytes:
    verts = [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (0.0, 200.0, 0.0)]
    rest = [(0.0, 0.0), (100.0, 0.0), (0.0, 200.0)]
    tris = [(0, 1, 2)]

    ba_pos = b"".join(struct.pack("<3f", *v) for v in verts)
    ba_rest = b"".join(struct.pack("<2f", *uv) for uv in rest)
    ba_tri = b"".join(struct.pack("<3I", *t) for t in tris)
    # Column-major affine matrix: scale 0.5, translate (250, 300) -> UV [0.25..0.30, 0.30..0.40]
    m3 = struct.pack("<9f", 0.5, 0.0, 0.0, 0.0, 0.5, 0.0, 250.0, 300.0, 1.0)

    mesh2d = _pack_map(
        [
            ("uiVertexCount2D", 0x05, struct.pack("<I", 3)),
            ("uiTriangleCount", 0x05, struct.pack("<I", 1)),
            ("baTri", 0x0F, ba_tri),
            ("baRest", 0x0F, ba_rest),
            ("baTex", 0x0F, ba_rest),
        ]
    )
    elem = _pack_map([("qsNameUTF8", 0x0F, b"FrontPanel")])
    fs2d = _pack_map(
        [
            ("iFabricIndex", 0x04, struct.pack("<i", 0)),
            ("m3LtoUV", 0x0D, m3),
            ("mapElement", 0x16, elem),
            ("mapMesh2D", 0x16, mesh2d),
        ]
    )
    pat = _pack_map(
        [
            ("uiPatternType", 0x05, struct.pack("<I", 0)),
            ("bVisible3D", 0x01, b"\x01"),
            ("bPatternVisible3D", 0x01, b"\x01"),
            ("bArchive", 0x01, b"\x00"),
            ("bNormalFlippedPattern", 0x01, b"\x01" if flipped else b"\x00"),
            ("fAdditionalRenderingThickness", 0x06, struct.pack("<f", 2.0)),
            ("baPosition3D", 0x0F, ba_pos),
            ("mapFabricShape2D", 0x16, fs2d),
        ]
    )
    base_col = _pack_map([("v4Color", 0x0C, struct.pack("<4f", 0.2, 0.4, 0.8, 1.0))])
    face_mat = _pack_map([("mapBaseColor", 0x16, base_col)])
    mat2d = _pack_map([("listFaceMaterial", 0x14, _pack_var_list(0x16, [face_mat]))])
    fabric = _pack_map(
        [
            ("qsNameUTF8", 0x0F, b"CottonBlue"),
            ("mapMaterial2D", 0x16, mat2d),
        ]
    )
    plist = _pack_map([("listPattern", 0x14, _pack_var_list(0x16, [pat]))])
    pe = _pack_map([("mapPatternList", 0x16, plist)])
    pac = _pack_map(
        [
            ("mapPatternEditor", 0x16, pe),
            ("listFabric", 0x14, _pack_var_list(0x16, [fabric])),
        ]
    )

    zpac_buf = io.BytesIO()
    with zipfile.ZipFile(zpac_buf, "w") as z:
        z.writestr("test.pac", pac)
    zprj_buf = io.BytesIO()
    with zipfile.ZipFile(zprj_buf, "w") as z:
        z.writestr("test.zpac", zpac_buf.getvalue())
    return zprj_buf.getvalue()


class TestZprj2Obj(unittest.TestCase):
    def test_roundtrip_pac_and_uv_atlas(self) -> None:
        raw = _make_synthetic_zprj(flipped=False)
        garment = load_garment_bytes(raw, "test.zprj")
        self.assertEqual(len(garment.patterns), 1)
        self.assertEqual(len(garment.fabrics), 1)
        self.assertEqual(garment.fabrics[0].name, "CottonBlue")
        pat = garment.patterns[0]
        self.assertEqual(pat.name, "FrontPanel")
        self.assertEqual(pat.triangles, [(0, 1, 2)])
        self.assertAlmostEqual(pat.uvs_atlas[0][0], 0.25, places=5)
        self.assertAlmostEqual(pat.uvs_atlas[0][1], 0.30, places=5)
        self.assertAlmostEqual(pat.uvs_atlas[1][0], 0.30, places=5)
        self.assertAlmostEqual(pat.uvs_atlas[2][1], 0.40, places=5)

    def test_flipped_winding(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(flipped=True), "flip.zprj")
        self.assertEqual(garment.patterns[0].triangles, [(0, 2, 1)])

    def test_write_obj_thin_and_thick(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(), "test.zprj")
        with tempfile.TemporaryDirectory() as td:
            thin_obj = Path(td) / "thin.obj"
            st_thin = write_obj(garment, thin_obj, uv_mode="atlas", thick=False)
            self.assertEqual(st_thin["vertices"], 3)
            self.assertEqual(st_thin["triangles"], 1)
            self.assertTrue((Path(td) / "thin.mtl").exists())
            mtl_txt = (Path(td) / "thin.mtl").read_text()
            self.assertIn("newmtl CottonBlue", mtl_txt)
            self.assertIn("Kd 0.2000 0.4000 0.8000", mtl_txt)

            thick_obj = Path(td) / "thick.obj"
            st_thick = write_obj(garment, thick_obj, uv_mode="pattern", thick=True)
            # 3 front + 3 back = 6 verts; 1 front + 1 back + 3 boundary edges * 2 = 8 tris
            self.assertEqual(st_thick["vertices"], 6)
            self.assertEqual(st_thick["triangles"], 8)

    def test_mirrored_scaled_t2d_uv_transform(self) -> None:
        # Pattern in 2D world space with mirrored & scaled mapTransformer2D:
        # p_local = (10, 20), T_2D = diag(-2, 0.5) + (100, 200) -> baRest = (80, 210)
        # m3LtoUV = diag(1, 1) + (500, 400) -> UV = (0.510, 0.420)
        verts = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0)]
        rest = [(80.0, 210.0), (60.0, 210.0), (80.0, 215.0)]
        tris = [(0, 1, 2)]
        mesh2d = _pack_map(
            [
                ("uiVertexCount2D", 0x05, struct.pack("<I", 3)),
                ("uiTriangleCount", 0x05, struct.pack("<I", 1)),
                ("baTri", 0x0F, b"".join(struct.pack("<3I", *t) for t in tris)),
                ("baRest", 0x0F, b"".join(struct.pack("<2f", *uv) for uv in rest)),
            ]
        )
        m3_uv = struct.pack("<9f", 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 500.0, 400.0, 1.0)
        t2d = struct.pack("<9f", -2.0, 0.0, 0.0, 0.0, 0.5, 0.0, 100.0, 200.0, 1.0)
        fs2d = _pack_map([("iFabricIndex", 0x04, struct.pack("<i", 0)), ("m3LtoUV", 0x0D, m3_uv), ("mapMesh2D", 0x16, mesh2d)])
        shape2d = _pack_map([("mapTransformer2D", 0x16, _pack_map([("m3Matrix", 0x0D, t2d)]))])
        pat = _pack_map(
            [
                ("uiPatternType", 0x05, struct.pack("<I", 0)),
                ("baPosition3D", 0x0F, b"".join(struct.pack("<3f", *v) for v in verts)),
                ("mapFabricShape2D", 0x16, fs2d),
                ("mapShape2D", 0x16, shape2d),
            ]
        )
        pac = _pack_map([("mapPatternEditor", 0x16, _pack_map([("mapPatternList", 0x16, _pack_map([("listPattern", 0x14, _pack_var_list(0x16, [pat]))]))]))])
        g = load_garment_bytes(pac, "t2d.pac")
        uvs = g.patterns[0].uvs_atlas
        self.assertAlmostEqual(uvs[0][0], 0.510, places=5)
        self.assertAlmostEqual(uvs[0][1], 0.420, places=5)
        self.assertAlmostEqual(uvs[1][0], 0.520, places=5)
        self.assertAlmostEqual(uvs[2][1], 0.430, places=5)

    def test_truncated_pac_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_pac(b"\x02\x04\x04")


if __name__ == "__main__":
    unittest.main()
