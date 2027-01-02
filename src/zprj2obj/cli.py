"""Command-line interface for zprj2obj."""

from __future__ import annotations

import argparse
import json
import sys
import traceback
import zipfile
from pathlib import Path

from .garment import load_garment
from .obj_writer import write_obj, write_zip


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="zprj2obj",
        description="Convert Marvelous Designer / CLO3D (.zprj / .zpac) garments to Wavefront OBJ + MTL + fabric properties, in one zip.",
    )
    sub = p.add_subparsers(dest="cmd")

    # `zprj2obj convert ...` (also default when invoked without subcommand)
    conv = sub.add_parser("convert", help="Convert a .zprj or .zpac file to a zip with OBJ, MTL, textures and fabric properties")
    _add_convert_args(conv)

    info = sub.add_parser("info", help="Inspect patterns, fabrics, buttons, and UVs in a .zprj / .zpac file")
    info.add_argument("input", help="Path to .zprj, .zpac, or .pac file")
    info.add_argument("--include-hidden", action="store_true", help="Include archived or hidden patterns")
    info.add_argument("--traceback", action="store_true", help="Print full Python traceback on errors")

    return p


def _add_convert_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="Path to .zprj, .zpac, or .pac file")
    p.add_argument("-o", "--output", help="Output .zip, or .obj for loose files (default: <input_stem>.zip)")
    p.add_argument(
        "--scale",
        type=float,
        default=0.001,
        help="Coordinate scale factor from mm (default: 0.001 = meters; use 0.1 for cm, 1.0 for mm)",
    )
    p.add_argument(
        "--uv-mode",
        choices=("atlas", "pattern"),
        default="atlas",
        help="UV coordinate mode: 'atlas' ([0..1] UV editor layout, default) or 'pattern' (physical 2D pattern coords)",
    )
    p.add_argument("--thick", action="store_true", help="Export double-sided thickened shells instead of thin mid-surface")
    p.add_argument(
        "--thickness-mm",
        type=float,
        default=None,
        help="Override shell thickness in mm when --thick is enabled (default: thickness of the pattern, or else of its fabric)",
    )
    p.add_argument("--no-rim", action="store_true", help="Skip boundary rim faces in --thick mode")
    p.add_argument("--include-hidden", action="store_true", help="Include archived or 3D-hidden patterns")
    p.add_argument("--no-buttons", action="store_true", help="Exclude embedded .btn button meshes")
    p.add_argument("--no-split", action="store_true", help="Do not emit per-pattern OBJ groups (g)")
    p.add_argument("--no-mtl", action="store_true", help="Do not write .mtl or extract embedded textures")
    p.add_argument("--no-fabric", action="store_true", help="Do not write physical fabric properties (.fabric.json)")
    p.add_argument("--diffuse-map", help="Picture to use as diffuse texture of all fabrics (e.g. baked atlas PNG); it is copied into the output")
    p.add_argument("--traceback", action="store_true", help="Print full Python traceback on errors")


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    # Allow shorthand `zprj2obj input.zprj -o out.obj` without typing `convert`.
    if args_list and args_list[0] not in ("convert", "info", "-h", "--help"):
        args_list = ["convert", *args_list]

    parser = _build_parser()
    args = parser.parse_args(args_list)
    if not args.cmd:
        parser.print_help()
        return 1

    try:
        in_path = Path(args.input)
        if not in_path.is_file():
            raise FileNotFoundError(f"Input file not found: {in_path}")

        garment = load_garment(in_path)
        if args.cmd == "info":
            print(json.dumps(garment.summary(include_hidden=args.include_hidden), ensure_ascii=False, indent=2))
            return 0

        out_path = Path(args.output) if args.output else in_path.with_suffix(".zip")
        writers = {".zip": write_zip, ".obj": write_obj}
        if out_path.suffix.lower() not in writers:
            raise ValueError(f"Output must end in .zip or .obj: {out_path}")
        if out_path.resolve() == in_path.resolve():
            raise ValueError(f"This would overwrite the input; choose another name with -o: {out_path}")
        stats = writers[out_path.suffix.lower()](
            garment,
            out_path,
            scale=args.scale,
            uv_mode=args.uv_mode,
            thick=args.thick,
            thickness_mm=args.thickness_mm,
            stitch_rim=not args.no_rim,
            include_hidden=args.include_hidden,
            include_buttons=not args.no_buttons,
            split_patterns=not args.no_split,
            write_mtl=not args.no_mtl,
            write_fabric=not args.no_fabric,
            override_diffuse_map=args.diffuse_map,
        )
        print(
            f"Wrote {out_path} ({stats['patterns']} patterns, {stats['buttons']} buttons, "
            f"{stats['vertices']} vertices, {stats['triangles']} triangles)"
        )
        return 0
    except (FileNotFoundError, ValueError, zipfile.BadZipFile, OSError) as exc:
        if getattr(args, "traceback", False):
            traceback.print_exc()
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
