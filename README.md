# zprj2obj

Offline, zero-dependency Python parser and converter for Marvelous Designer / CLO3D garment files (`.zprj` and `.zpac`) to standard Wavefront `.obj` + `.mtl`, with the physical properties and the look of the fabrics as JSON.

No Marvelous Designer or CLO3D installation is required.

## Installation

```bash
# Install directly as a CLI tool via uv
uv tool install git+https://github.com/qo0ocky/zprj2obj.git

# Or clone for local development
git clone https://github.com/qo0ocky/zprj2obj.git
cd zprj2obj
uv sync
```

## Features

- **Pure Python standard library** — zero external runtime dependencies.
- **Supports `.zprj` and `.zpac`** — manually verified on real `.zprj` / `.zpac` garments saved with Marvelous Designer 9, 10, 12, and Personal builds (automated tests use synthetic fixtures).
- **3D Garment Geometry** — extracts draped 3D vertex positions (`baPosition3D`), triangle topology (`baTri`), smooth normals, and per-pattern winding (`bNormalFlippedPattern`).
- **Dual UV Modes**:
  - `atlas` (default): transforms 2D pattern coordinates (`baRest`) through `m3LtoUV · inv(mapTransformer2D.m3Matrix) / 1000` (falling back to `m3LtoUV · baTex / 1000` when 2D transform metadata is absent) to reproduce `[0, 1]` UV Editor tile coordinates compatible with baked diffuse maps such as `garment_[Diffuse].png`.
  - `pattern`: exports physical 2D rest pattern coordinates (`baRest` scaled to output units) for downstream cloth simulation pipelines.
- **Thin & Thick Export**:
  - `--thin` (default): clean single-layer mid-surface mesh.
  - `--thick`: generates front/back offset shells plus stitched boundary rim using each pattern's rendering thickness, or else that of its fabric (or `--thickness-mm`).
- **Buttons (`.btn`) & Fabric Materials**:
  - Extracts button meshes embedded inside `.btn` entries transformed by `m4OffsetMatrix` (disable with `--no-buttons`).
  - Exports `.mtl` with color, specular color, shininess, opacity and metalness of the fabrics, and embedded textures extracted from the `.zpac` archive.
- **Nothing Made Up** — a value the garment file does not hold is left out of the outputs, not replaced by a default.
- **Fabric Properties** — stretch, shear, bending, weight, thickness and friction, as well as color, opacity and gloss of every fabric as `.fabric.json` (disable with `--no-fabric`), see [below](#fabric-properties).
- **One Zip by Default** — all files of a garment in one archive; an output name ending in `.obj` writes loose files instead.

## Usage

```bash
# Convert a single .zprj or .zpac file; writes garment.zip
zprj2obj garment.zprj

# Write loose files instead: garment.obj, garment.mtl, garment.fabric.json, garment_textures/
zprj2obj garment.zprj -o garment.obj

# Export with physical 2D pattern coordinates (ideal for cloth simulation)
zprj2obj garment.zprj --uv-mode pattern --no-buttons

# Export thickened double-sided shells (1.0 mm thickness)
zprj2obj garment.zprj -o garment_thick.zip --thick --thickness-mm 1.0

# Inspect patterns, fabrics, buttons, and UV ranges without writing files
zprj2obj info garment.zprj
```

## Python API

```python
from zprj2obj import load_garment, write_obj, write_zip

garment = load_garment("garment.zprj")
write_zip(garment, "garment.zip", uv_mode="atlas", include_buttons=True)
write_obj(garment, "garment.obj", write_fabric=False)  # loose files, same options
```

## Fabric Properties

OBJ and MTL have no place for most properties of a fabric, so they are written to `garment.fabric.json`. `name` is the material name in the OBJ (`usemtl`) and the MTL (`newmtl`), `patterns` lists the pattern pieces made of that fabric.

```json
{
  "format": "zprj2obj.fabric",
  "version": 1,
  "source": "garment.zprj",
  "raw_units": { "fSuK": "g/s^2", "fBuK": "g*mm^2/(s^2*rad)", "fDensity": "g/mm^2" },
  "fabrics": [
    {
      "index": 0,
      "name": "Fabric_0",
      "preset": "Default",
      "patterns": ["Pattern2D_1", "Pattern2D_2"],
      "si": {
        "stretch_stiffness_u_n_per_m": 100.0,
        "stretch_stiffness_v_n_per_m": 100.0,
        "shear_stiffness_n_per_m": 10.0,
        "bending_stiffness_u_n_m": 1e-07,
        "bending_stiffness_v_n_m": 6e-07,
        "areal_density_kg_per_m2": 0.3,
        "thickness_m": 0.0005,
        "friction_coefficient": 0.03
      },
      "raw": { "fSuK": 100000.0, "fBuK": 100.0, "fDensity": 0.0003 },
      "look": {
        "base_color": [1.0, 1.0, 1.0],
        "opacity": 1.0,
        "glossiness": 0.5,
        "reflection_intensity": 0.15,
        "metalness": 0.0,
        "shininess": 28.7632,
        "specular_color": [0.075, 0.075, 0.075]
      }
    }
  ]
}
```

(`raw_units` and `raw` are shortened here.)

- `raw` holds every number of the fabric's physical properties as stored in the garment file, under its original key.
- `si` holds the same values in SI units, for the keys listed in `raw_units`. A value the file does not contain is left out.
- `look` holds the appearance of the front face as stored, without conversion. Many authors leave it at the defaults of Marvelous Designer and paint textures in another program; where such textures exist, they say more.
- The file format is not documented. The units follow published CLO fabric data and were checked for plausibility against named fabric presets (a 468 g/m² rib knit is stored as 0.000468).
- `u` and `v` are the two fabric directions as named in the file. Which one is weft and which one is warp has not been verified.
- The values belong to the solver of Marvelous Designer / CLO3D. Other solvers may need their own calibration.

## Privacy

Exports never name the folders files came from: absolute paths found in a garment file, or given on the command line, are cut down to the file name. Zip archives carry no time stamps. Names and textures chosen by the author of the garment are kept as they are.

## Tests

```bash
uv run python -m unittest discover -s tests -v
```

Automated unit tests run on purely synthetic `.pac` / `.zprj` fixtures (no proprietary files are bundled in this repository). Real-world compatibility across MD 9 / 10 / 12 / Personal garments was verified manually outside CI.

## Scope & Legal Notice

This repository contains only original Python source code for reading `.zprj` / `.zpac` containers for interoperability with open 3D tools such as Blender. It does not bundle, redistribute, or invoke any proprietary Marvelous Designer or CLO3D binaries or assets. Licensed under MIT (see [LICENSE](LICENSE)).
