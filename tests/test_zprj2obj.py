"""Unit tests for zprj2obj using synthetic CLO .pac / .zpac / .zprj payloads."""

from __future__ import annotations

import contextlib
import io
import json
import math
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from zprj2obj import ButtonMesh, load_garment_bytes, parse_pac, write_obj, write_zip
from zprj2obj.cli import main
from zprj2obj.obj_writer import build_files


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


PHYSICAL = {"fSuK": 100000.0, "fSvK": 50000.0, "fHK": 10000.0, "fBuK": 600.0, "fBvK": 2000.0, "fDensity": 0.0003, "fThickness": 0.5, "fFriction": 0.03}


def _pack_physical(numbers: dict[str, float], preset: str = "Denim") -> bytes:
    raw = _pack_map([("fMassDensity", 0x06, struct.pack("<f", 0.25))])
    return _pack_map(
        [(k, 0x06, struct.pack("<f", v)) for k, v in numbers.items()]
        + [("enFabricType", 0x05, struct.pack("<I", 2)), ("qsPhysicalPropertyNameUTF8", 0x0F, preset.encode()), ("mapRawData", 0x16, raw)]
    )


def _make_synthetic_zprj(flipped: bool = False, physical: bytes | None = None, textures: dict[str, bytes] | None = None, fabric_name: str = "CottonBlue", look: dict[str, float | tuple[float, ...]] | None = None, color: bool = True, rendering_thickness: float = 2.0) -> bytes:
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
            ("fAdditionalRenderingThickness", 0x06, struct.pack("<f", rendering_thickness)),
            ("baPosition3D", 0x0F, ba_pos),
            ("mapFabricShape2D", 0x16, fs2d),
        ]
    )
    base_col = _pack_map([("v4Color", 0x0C, struct.pack("<4f", 0.2, 0.4, 0.8, 1.0))])
    textures = textures or {}
    tex_items = [_pack_map([("qsFileNameUTF8", 0x0F, name.encode())]) for name in textures]
    look_items = [(k, 0x0C, struct.pack("<4f", *v)) if isinstance(v, tuple) else (k, 0x06, struct.pack("<f", v)) for k, v in (look or {}).items()]
    face_mat = _pack_map([*([("mapBaseColor", 0x16, base_col)] if color else []), *look_items, *([("listTexture", 0x14, _pack_var_list(0x16, tex_items))] if tex_items else [])])
    mat2d = _pack_map([("listFaceMaterial", 0x14, _pack_var_list(0x16, [face_mat]))])
    fabric = _pack_map(
        [
            ("qsNameUTF8", 0x0F, fabric_name.encode()),
            ("mapMaterial2D", 0x16, mat2d),
            *([("mapPhysical", 0x16, physical)] if physical is not None else []),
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
        for name, data in textures.items():
            z.writestr(name, data)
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

    def _run(self, *args: str | Path) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def _fabric_json(self, physical: bytes | None) -> dict:
        garment = load_garment_bytes(_make_synthetic_zprj(physical=physical), "test.zprj")
        with tempfile.TemporaryDirectory() as td:
            write_obj(garment, Path(td) / "g.obj")
            return json.loads((Path(td) / "g.fabric.json").read_text(encoding="utf-8"))

    def test_fabric_json_links_numbers_to_material_and_patterns(self) -> None:
        q = self._fabric_json(_pack_physical(PHYSICAL))
        self.assertEqual((q["format"], q["version"]), ("zprj2obj.fabric", 1))
        self.assertEqual(len(q["fabrics"]), 1)
        f = q["fabrics"][0]
        self.assertEqual((f["name"], f["preset"], f["patterns"]), ("CottonBlue", "Denim", ["FrontPanel"]))

    def test_fabric_json_keeps_raw_numbers(self) -> None:
        raw = self._fabric_json(_pack_physical(PHYSICAL))["fabrics"][0]["raw"]
        self.assertEqual(raw["fSuK"], 100000.0)
        self.assertEqual(raw["fDensity"], 0.0003)  # not 0.0003000000142492354
        self.assertEqual(raw["enFabricType"], 2)
        self.assertEqual(raw["mapRawData"], {"fMassDensity": 0.25})
        self.assertNotIn("qsPhysicalPropertyNameUTF8", raw)

    def test_fabric_json_converts_to_si(self) -> None:
        si = self._fabric_json(_pack_physical(PHYSICAL))["fabrics"][0]["si"]
        expected = {
            "stretch_stiffness_u_n_per_m": 100.0,
            "stretch_stiffness_v_n_per_m": 50.0,
            "shear_stiffness_n_per_m": 10.0,
            "bending_stiffness_u_n_m": 6e-7,
            "bending_stiffness_v_n_m": 2e-6,
            "areal_density_kg_per_m2": 0.3,
            "thickness_m": 0.0005,
            "friction_coefficient": 0.03,
        }
        self.assertEqual(set(si), set(expected))
        for k, v in expected.items():
            self.assertTrue(math.isclose(si[k], v, rel_tol=1e-6), (k, si[k], v))

    def test_fabric_json_without_physical_data(self) -> None:
        f = self._fabric_json(None)["fabrics"][0]
        self.assertEqual((f["preset"], f["si"], f["raw"]), (None, {}, {}))

    def test_fabric_json_leaves_out_numbers_json_cannot_hold(self) -> None:
        f = self._fabric_json(_pack_physical({"fSuK": float("nan"), "fSvK": float("inf"), "fHK": 1000.0}))["fabrics"][0]
        self.assertEqual(f["si"], {"shear_stiffness_n_per_m": 1.0})
        self.assertNotIn("fSuK", f["raw"])

    def _files(self, **fixture) -> tuple[dict, str]:
        garment = load_garment_bytes(_make_synthetic_zprj(**fixture), "test.zprj")
        files, _ = build_files(garment, "g")
        return json.loads(files["g.fabric.json"])["fabrics"][0], files["g.mtl"].decode()

    def test_look_is_taken_from_the_file(self) -> None:
        look = {"fGlossiness": 0.7, "fReflectionIntensity": 0.4, "fMetalness": 0.1, "fShininess": 83.5, "v4Specular": (0.28, 0.27, 0.26, 1.0)}
        fabric, mtl = self._files(look=look)
        self.assertEqual(
            fabric["look"],
            {"base_color": [0.2, 0.4, 0.8], "opacity": 1.0, "glossiness": 0.7, "reflection_intensity": 0.4, "metalness": 0.1, "shininess": 83.5, "specular_color": [0.28, 0.27, 0.26]},
        )
        for line in ("Kd 0.2000 0.4000 0.8000", "Ks 0.2800 0.2700 0.2600", "Ns 83.5000", "d 1.0000", "Pm 0.1000"):
            self.assertIn(line, mtl.splitlines())

    def test_values_the_file_does_not_have_are_not_made_up(self) -> None:
        fabric, mtl = self._files(color=False)
        self.assertEqual(fabric["look"], {})
        self.assertEqual([q for q in mtl.splitlines() if q and not q.startswith("#")], ["newmtl CottonBlue"])

    def test_button_material_has_no_made_up_values(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(), "test.zprj")
        garment.buttons.append(ButtonMesh(0, "Button_0", 0, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0.0, 0.0)] * 3, [(0, 1, 2)]))
        mtl = build_files(garment, "g")[0]["g.mtl"].decode()
        self.assertEqual(mtl.split("newmtl Button")[1].strip(), "")

    def test_thick_uses_the_fabric_thickness_if_the_pattern_has_none(self) -> None:
        raw = _make_synthetic_zprj(physical=_pack_physical({"fThickness": 0.5}), rendering_thickness=0.0)
        obj = build_files(load_garment_bytes(raw, "test.zprj"), "g", thick=True, scale=1.0)[0]["g.obj"].decode()
        self.assertEqual({float(q.split()[3]) for q in obj.splitlines() if q.startswith("v ")}, {0.25, -0.25})

    def test_thick_without_any_thickness_asks_for_one(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(rendering_thickness=0.0), "test.zprj")
        with self.assertRaisesRegex(ValueError, "thickness"):
            build_files(garment, "g", thick=True)
        self.assertEqual(build_files(garment, "g", thick=True, thickness_mm=1.0)[1]["vertices"], 6)

    def test_info_of_a_fabric_without_color(self) -> None:
        q = load_garment_bytes(_make_synthetic_zprj(color=False), "test.zprj").summary()["fabrics"][0]
        self.assertEqual((q["base_color"], q["opacity"]), (None, None))

    def test_write_fabric_can_be_switched_off(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(physical=_pack_physical(PHYSICAL)), "test.zprj")
        with tempfile.TemporaryDirectory() as td:
            write_obj(garment, Path(td) / "g.obj", write_fabric=False)
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()), ["g.mtl", "g.obj"])

    def test_cli_writes_one_zip_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dress.zprj"
            src.write_bytes(_make_synthetic_zprj(physical=_pack_physical(PHYSICAL), textures={"blue.png": b"picture"}))
            code, _, err = self._run(src)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()), ["dress.zip", "dress.zprj"])
            with zipfile.ZipFile(Path(td) / "dress.zip") as z:
                self.assertEqual(sorted(z.namelist()), ["dress.fabric.json", "dress.mtl", "dress.obj", "dress_textures/blue.png"])
                self.assertEqual(z.read("dress_textures/blue.png"), b"picture")
                self.assertIn("map_Kd dress_textures/blue.png", z.read("dress.mtl").decode())
                self.assertIn("mtllib dress.mtl", z.read("dress.obj").decode())

    def test_cli_obj_output_keeps_loose_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dress.zprj"
            src.write_bytes(_make_synthetic_zprj())
            self.assertEqual(self._run(src, "-o", Path(td) / "out" / "a.obj")[0], 0)
            self.assertEqual(sorted(p.name for p in (Path(td) / "out").iterdir()), ["a.fabric.json", "a.mtl", "a.obj"])

    def test_cli_no_fabric(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dress.zprj"
            src.write_bytes(_make_synthetic_zprj())
            self.assertEqual(self._run(src, "--no-fabric")[0], 0)
            with zipfile.ZipFile(Path(td) / "dress.zip") as z:
                self.assertEqual(sorted(z.namelist()), ["dress.mtl", "dress.obj"])

    def test_cli_refuses_other_output_types(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dress.zprj"
            src.write_bytes(_make_synthetic_zprj())
            code, _, err = self._run(src, "-o", Path(td) / "dress.rar")
            self.assertEqual(code, 1)
            self.assertIn(".zip or .obj", err)

    def test_cli_never_overwrites_its_input(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "dress.zip"
            data = _make_synthetic_zprj()
            src.write_bytes(data)
            code, _, err = self._run(src)
            self.assertEqual(code, 1)
            self.assertIn("overwrite", err)
            self.assertEqual(src.read_bytes(), data)

    def test_zip_says_nothing_about_when_or_where_it_was_made(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(physical=_pack_physical(PHYSICAL)), "test.zprj")
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a" / "g.zip", Path(td) / "b" / "g.zip"
            write_zip(garment, a)
            write_zip(garment, b)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            with zipfile.ZipFile(a) as z:
                self.assertEqual({i.date_time for i in z.infolist()}, {(1980, 1, 1, 0, 0, 0)})

    def test_no_folder_names_in_any_output(self) -> None:
        for folder in ("C:\\Users\\somebody\\cloth\\", "/home/somebody/cloth/"):
            physical = _pack_physical(PHYSICAL, preset=f"{folder}Denim.psp")
            garment = load_garment_bytes(_make_synthetic_zprj(physical=physical), f"{folder}test.zprj")
            with tempfile.TemporaryDirectory() as td:
                picture = Path(td) / "somebody" / "baked.png"
                picture.parent.mkdir()
                picture.write_bytes(b"picture")
                write_zip(garment, Path(td) / "g.zip", override_diffuse_map=str(picture))
                with zipfile.ZipFile(Path(td) / "g.zip") as z:
                    for name in z.namelist():
                        self.assertNotIn(b"somebody", name.encode() + z.read(name), name)
                    self.assertEqual(z.read("g_textures/baked.png"), b"picture")
                    self.assertIn("map_Kd g_textures/baked.png", z.read("g.mtl").decode())
                    self.assertEqual(json.loads(z.read("g.fabric.json"))["fabrics"][0]["preset"], "Denim.psp")

    def test_folder_names_are_cut_from_fabric_names(self) -> None:
        for name, expected in (("D:\\somebody\\wool.zfab", "wool.zfab"), ("/home/somebody/wool.zfab", "wool.zfab"), ("Front/Back", "Front_Back")):
            self.assertEqual(load_garment_bytes(_make_synthetic_zprj(fabric_name=name), "test.zprj").fabrics[0].name, expected)

    def test_missing_diffuse_map_is_reported(self) -> None:
        garment = load_garment_bytes(_make_synthetic_zprj(), "test.zprj")
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                write_zip(garment, Path(td) / "g.zip", override_diffuse_map=str(Path(td) / "none.png"))
            self.assertEqual(list(Path(td).iterdir()), [])

    def test_truncated_pac_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_pac(b"\x02\x04\x04")


if __name__ == "__main__":
    unittest.main()
