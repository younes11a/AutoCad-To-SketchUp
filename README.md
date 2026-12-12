# CAD to 3D for SketchUp

Turn a CAD drawing into a 3D model in a few clicks.

Open a DWG or DXF file, choose which layers to build, set each layer's height and base level, preview the result in 3D, and export a `.dae` file that opens straight in SketchUp.

---

## Table of contents

- [Overview](#overview)
- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start (desktop app)](#quick-start-desktop-app)
- [Command-line usage](#command-line-usage)
- [Command-line options](#command-line-options)
- [How walls are built](#how-walls-are-built)
- [Supported drawing content](#supported-drawing-content)
- [Importing into SketchUp](#importing-into-sketchup)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Acknowledgements](#acknowledgements)

---

## Overview

Most 2D floor plans and site drawings are saved as DWG files. SketchUp can import those as flat linework, but turning them into solid 3D geometry usually means tracing and extruding everything by hand.

This tool automates that step. You tell it how tall each layer should be (walls 3000, slab 200, columns 3500, and so on) and it extrudes the drawing into a solid mesh. The result is exported in formats SketchUp imports directly.

A native `.skp` file cannot be written outside of SketchUp itself, so the tool exports **COLLADA (`.dae`)** and **Wavefront OBJ (`.obj`)**. Import the `.dae` into SketchUp and save it as `.skp` from there.

## Features

- **Desktop app** with a window: open a file, edit layer settings in a table, rotate a live 3D preview, export.
- **Command-line script** for batch work and automation.
- **DWG support** through an external converter (ODA File Converter or LibreDWG). DXF files work with no converter at all.
- **Per-layer control** of height, base elevation, and whether the layer is built.
- **Automatic wall merging:** two parallel lines that form the faces of one wall become a single wall, using their real spacing as the thickness.
- **Duplicate line removal**, a common cause of doubled geometry.
- **Unit handling:** millimetres, centimetres, metres, inches and feet. Output is always in metres with Z up, which is what SketchUp expects.
- **No Python packages to install.** Everything uses the Python standard library.

## How it works

```
 plan.dwg
    |
    |  (1) DWG -> DXF     via ODA File Converter or LibreDWG's dwg2dxf
    v
 plan.dxf
    |
    |  (2) read lines, polylines and circles, grouped by layer
    v
 2D shapes per layer
    |
    |  (3) extrude each layer to the height and base level you choose
    |      - closed shapes become solid blocks
    |      - line pairs become single walls
    |      - lone lines become walls with a set thickness
    v
 triangle mesh
    |
    |  (4) write COLLADA and OBJ
    v
 plan.dae / plan.obj  ->  import into SketchUp  ->  Save As .skp
```

If you start from a DXF, step 1 is skipped.

## Requirements

| Requirement | Needed for | Notes |
|---|---|---|
| Python 3.8 or newer | Everything | Download from [python.org](https://www.python.org/downloads/). |
| tkinter | The desktop app only | Included with Python on Windows and macOS. On Linux: `sudo apt install python3-tk`. |
| A DWG converter | `.dwg` files only | Either ODA File Converter or LibreDWG. Not needed for `.dxf` files. |
| SketchUp | Using the result | The importer for `.dae` is available in SketchUp desktop. |

### Choosing a DWG converter

**ODA File Converter** (recommended). A normal installer with a graphical interface, free to download from the Open Design Alliance. It handles recent AutoCAD versions well. Download it from <https://www.opendesign.com/guestfiles/oda_file_converter>.

**LibreDWG.** A free, open-source command-line tool that provides the `dwg2dxf` command. It can struggle with the newest DWG versions. Download it from <https://www.gnu.org/software/libredwg/>, or install it with a package manager:

```bash
# macOS (Homebrew)
brew install libredwg

# Debian / Ubuntu
sudo apt install libredwg-tools
```

You only need one of the two. The tool looks for `dwg2dxf` first, then `ODAFileConverter`.

> **Note:** This project calls these converters as separate programs. It does not include or copy their code, and each keeps its own license and terms.

## Installation

There is nothing to install beyond Python and, for DWG files, a converter.

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
```

Or simply download `cad_to_3d_app.py` (and optionally `dwg_to_3d.py`) and put them in any folder.

### Making the converter easy to find

The tool finds a converter automatically if the command is on your system `PATH`. To check:

```bash
dwg2dxf --version
```

If you get "not recognized" or "command not found", the folder containing the converter is not on your `PATH`. See [Troubleshooting](#troubleshooting).

## Quick start (desktop app)

```bash
python cad_to_3d_app.py
```

You can also double-click the file on Windows.

1. Click **Open DWG / DXF** and choose your drawing. A DWG is converted to DXF automatically in a temporary folder.
2. Pick your **Units**. This must match the units the drawing was made in, or the model will come out at the wrong size.
3. Set the **Default height** and **Wall thickness** (both in drawing units).
4. In the **Layers** table, tick the layers you want built. For each one, set the **Base Z** (the elevation it starts at) and its **Height**.
5. Click **Update preview**. Drag the preview with the mouse to rotate it.
6. Click **Export for SketchUp**. It saves a `.dae` and a matching `.obj`.

### Example layer settings

| Layer | Build | Base Z | Height | Result |
|---|---|---|---|---|
| WALLS | yes | 0 | 3000 | Walls rising 3 m from the floor |
| SLAB | yes | -200 | 200 | A 200 mm floor slab below the walls |
| COLUMNS | yes | 0 | 3500 | Round or square columns slightly taller than the walls |
| DIMENSIONS | no | | | Left out of the model |

## Command-line usage

The script needs the input file as its first argument.

List the layers in a drawing:

```bash
python dwg_to_3d.py plan.dwg --list
```

Build a model with the default height for everything:

```bash
python dwg_to_3d.py plan.dwg --units mm --height 3000
```

Set heights and elevations per layer:

```bash
python dwg_to_3d.py plan.dwg --units mm \
  --layer WALLS=3000 \
  --layer COLUMNS=3500 \
  --layer SLAB=200 --elevation SLAB=-200 \
  --skip DIMENSIONS --skip HATCH
```

Choose the output name:

```bash
python dwg_to_3d.py plan.dwg --out build/house
```

This writes `build/house.dae` and `build/house.obj`.

## Command-line options

| Option | Default | Description |
|---|---|---|
| `input` | (required) | Path to a `.dwg` or `.dxf` file. |
| `--units {mm,cm,m,in,ft}` | `mm` | Units the drawing was made in. |
| `--height N` | `3000` | Extrusion height, in drawing units, for layers with no `--layer` entry. |
| `--layer NAME=HEIGHT` | | Height for one layer. Repeat for more layers. |
| `--elevation NAME=Z` | `0` | Base elevation for one layer. Repeat for more layers. |
| `--skip NAME` | | Leave a layer out entirely. Repeat for more layers. |
| `--thickness N` | `200` | Wall thickness, in drawing units, for lines that have no partner to pair with. |
| `--no-pair` | off | Turn off automatic merging of parallel line pairs. |
| `--list` | | Print the layers and shape counts, then exit. |
| `--out NAME` | input name | Output file name without extension. |

Layer names are case-sensitive and must match the names shown by `--list`. If a layer name contains spaces, quote the whole argument: `--layer "A-WALL FULL=3000"`.

## How walls are built

CAD drawings represent walls in different ways, and the tool handles each one:

- **Two parallel lines (most common).** One line per wall face. The tool finds pairs of parallel lines that are close together and overlap along their length, then builds one wall between them. The thickness is the real distance between the lines.
- **A closed outline** (a rectangle polyline, for example). Treated as a solid block, extruded straight up.
- **A single line or open polyline.** Treated as a wall centreline and given the thickness you set.
- **Duplicate lines** (the same line drawn twice) are removed before anything else, so they cannot create doubled walls.

Two lines are paired only when they are:

- within about 0.3 degrees of parallel,
- no further apart than **three times the wall thickness setting**, and
- overlapping along at least 30 percent of the shorter line.

If your walls are thicker than three times the thickness setting, raise **Wall thickness** (or `--thickness`) so they are still paired.

## Supported drawing content

| Drawing element | Supported | Result |
|---|---|---|
| `LINE` | Yes | Wall (paired or single) |
| `LWPOLYLINE` open | Yes | Wall segments |
| `LWPOLYLINE` closed | Yes | Solid block |
| `POLYLINE` (2D) open / closed | Yes | Wall segments / solid block |
| `CIRCLE` | Yes | Solid cylinder (32 sides) |
| `ARC`, `ELLIPSE`, `SPLINE` | No | Skipped |
| Curved polyline segments (bulges) | No | Drawn as straight segments |
| `TEXT`, `MTEXT`, `DIMENSION`, `HATCH` | No | Skipped |
| `INSERT` (blocks) | No | Skipped |
| 3D solids, meshes, Z coordinates | No | Z values are ignored; drawing is treated as flat |

## Importing into SketchUp

1. Open SketchUp (desktop version).
2. Choose **File → Import**.
3. Set the file type to **COLLADA (`*.dae`)**, select your exported file, and click **Import**.
4. Place the model in your scene.
5. Choose **File → Save As** to save it as a `.skp` file.

If the model appears at the wrong size, the **Units** setting did not match the drawing. Re-export with the correct units.

If a surface looks inside out, right-click it and choose **Reverse Faces**.

## Project structure

```
.
├── cad_to_3d_app.py   # Desktop app (window, layer table, 3D preview, export)
├── dwg_to_3d.py       # Command-line version of the same pipeline
├── README.md
└── LICENSE
```

`cad_to_3d_app.py` is self-contained, so it can be copied on its own. `dwg_to_3d.py` contains the same conversion code with a command-line interface.

## Troubleshooting

**`error: the following arguments are required: input`**
You ran `dwg_to_3d.py` without a file. Add the file name: `python dwg_to_3d.py plan.dwg --list`. For a window with buttons, run `cad_to_3d_app.py` instead.

**"No DWG converter found"**
Neither `dwg2dxf` nor `ODAFileConverter` could be found. Install one (see [Requirements](#requirements)) and make sure its folder is on your `PATH`. Restart the app or terminal afterwards. The quickest workaround is to save the drawing as DXF from your CAD program and open that instead.

**Adding a folder to PATH on Windows**
1. Copy the folder that contains the converter's `.exe` file.
2. Press the Windows key, type "environment variables", and open **Edit the system environment variables**.
3. Click **Environment Variables**, select **Path** under User variables, and click **Edit**.
4. Click **New**, paste the folder, and click **OK** on every window.
5. Open a new terminal and test with `dwg2dxf --version`.

ODA File Converter is installed in a folder whose name includes its version number, so automatic detection can miss it. If that happens, add its install folder to your `PATH` the same way.

**"No lines, polylines or circles found"**
The DXF may be in binary format. Re-save it as an **ASCII DXF**. The drawing may also contain only elements that are not supported (see the table above).

**The model is huge or tiny**
Check the **Units** setting. A drawing made in millimetres but read as metres will be 1000 times too large.

**Walls appear doubled**
Make sure **Merge parallel line pairs into one wall** is ticked (or that you did not pass `--no-pair`). If walls are thicker than three times the thickness setting, raise the thickness so the pairs are detected.

**Gaps or overlaps at wall corners**
Walls are built as separate pieces and are not trimmed where they meet. Small overlaps or gaps at corners are expected and can be tidied up in SketchUp.

**A DWG fails to convert**
Some DWG versions are not supported by every converter. Try the other converter, or open the file in a CAD program and save it as DXF.

**The preview is slow**
Very large drawings are drawn with a reduced number of triangles in the preview, but the exported file contains everything. Turn off layers you do not need.

**tkinter is missing (Linux)**
Install it with `sudo apt install python3-tk`.

## Limitations

- DWG files need an external converter. The tool cannot read DWG directly.
- Output is `.dae` and `.obj`, not a native `.skp` file.
- Only straight lines, polylines and circles are supported. Arcs, splines, text, dimensions, hatches and blocks are skipped.
- The drawing is treated as 2D. Z coordinates are ignored.
- Closed shapes inside other closed shapes are built as separate solids. Holes, such as door and window openings or a courtyard inside a footprint, are not cut out.
- Walls are not joined or trimmed at corners.
- No materials or colours are exported.

## Roadmap

Ideas for future versions. Contributions are welcome.

- [ ] Support for arcs and curved polyline segments
- [ ] Cutting door and window openings in walls
- [ ] Holes in closed shapes
- [ ] Corner joining and trimming for walls
- [ ] Block (`INSERT`) support
- [ ] Per-layer colours in the exported model
- [ ] A generated Ruby script that builds native SketchUp groups, one per layer
- [ ] Packaged downloads (Windows `.exe`, macOS app)

## Contributing

Issues and pull requests are welcome.

1. Fork the repository and create a branch for your change.
2. Keep the code dependency-free (standard library only) so it stays easy to run.
3. If you fix a bug, include a small sample DXF that reproduces it, if possible.
4. Open a pull request describing what changed and why.

When reporting a problem, please include your Python version, your operating system, which converter you used, and, if you can share it, a small DXF that shows the issue.

## License

Released under the MIT License. See the [LICENSE](LICENSE) file for details.

## Acknowledgements

- [LibreDWG](https://www.gnu.org/software/libredwg/) and the [Open Design Alliance](https://www.opendesign.com/) for their DWG conversion tools, which this project can call but does not include.
- SketchUp is a trademark of its respective owner. This project is not affiliated with or endorsed by Trimble, Autodesk, or the Open Design Alliance.
