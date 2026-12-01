# open-wide: a printable jaw stretcher

A hand-squeezed jaw-opening (trismus) stretcher that prints in PETG with no hardware besides the printed parts.

![The printed stretcher](docs/images/photo.jpg)

**Printing, assembly and use: <https://nocnokneo.github.io/open-wide/>**

Also on [MakerWorld](https://makerworld.com/en/models/3608272-open-wide-jaw-stretcher-for-trismus-rehab) and [NIH 3D](https://3d.nih.gov/doi/023862/1).

> **This is a hobby design, not a medical device.**
> Nobody has tested, certified or clinically reviewed it, and stretching a jaw can cause injury.
> Build and use it at your own risk, and ask your clinician first.

Status: one copy printed (Bambu P1S, PETG) and in use by the author.

## How it works

| Goal | How |
| --- | --- |
| The lower mouthpiece follows the jaw's curved path | The main pivot is placed so the lower tray's hinge follows the modelled jaw path within about 1.3 mm over the whole range, 17 to 46 mm |
| The mouthpieces stay flat on the teeth | The lower tray swings freely on a hinge under the teeth and levels itself |
| The mouthpieces fit the teeth | Horseshoe trays with a rimmed channel for the teeth |
| The opening has an adjustable limit | Thumbscrew between the handles, with a millimetre scale; hard stop at 46 mm |
| Little opening is lost to flex | The arms and handles bend most next to the pivot, so they taper to 36 mm deep there; gussets keep the upper tray from hinging where it meets its stem |

Every joint is a pin or a hook, so nothing slides under load.
A sliding joint would carry a large sideways load here, and in printed plastic it would lose a third or more of the squeeze to friction and could stick open.

The jaw is modelled as rotating about a point 78 mm behind and 4 mm below the upper incisal edge, which gives the usual path: straight down at first, then back by about 14 mm at 45 mm of opening.

![Sections at three openings](docs/images/sections_overview.png)

## What is checked

`make.py` rebuilds every STL and render and fails if any check does.
Results are in `report.txt`.

* No two parts overlap at any opening from closed to 46 mm, including the pins, screw and nut.
* The lower tray stays hooked at every tilt it reaches in use, with at least 30° to spare.
* The nut threads onto the screw, and the thread has the handedness set in `design.py`.
* Every STL, read back the way a slicer reads it, is a closed solid with no broken edges, and fits a 250 mm bed.

It also estimates how much opening the device gives away at the stop under 50 N between the teeth.
`stiffness.py` solves the base, lever and upper mouthpiece by finite elements, on voxels, with solid walls and shells and softer infill as the guide's print settings make them; the pivot pin and the play in the joints are added by hand.

## Changing the design

Every dimension is a named field of `Design` in `design.py`.

```
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python make.py
```

| Path | Contents |
| --- | --- |
| `design.py` | Parameters, kinematic layout, side profiles |
| `kinematics.py` | Jaw model and pivot fit |
| `parts.py` | 3D parts |
| `assembly.py` | Poses of the parts |
| `make.py` | Checks, STL export, renders |
| `stiffness.py`, `fea.py` | Flex under load, by finite elements |
| `docs/` | The guide, served by GitHub Pages |
| `publishing/` | Listing text for MakerWorld and NIH 3D |

## Releasing

Pushing a tag `v1`, `v2`, … publishes a GitHub release (`.github/workflows/release.yml`) with two files: the guide printed to PDF, and a zip of the STLs with that PDF.
The MakerWorld and NIH 3D listings have no upload API, so update them by hand from that zip: see `publishing/listing.md`.

## Numbers

* Page visits and button clicks: <https://open-wide.goatcounter.com>.
* Downloads of each release file: `gh api repos/nocnokneo/open-wide/releases --jq '.[] | .tag_name as $tag | .assets[] | "\($tag) \(.name) \(.download_count)"'`
* Repository views and clones for the last 14 days: the repo's Insights → Traffic page.

## License

* Python source: MIT, see `LICENSE`.
* STL models, images and documentation: CC BY 4.0, see `LICENSE-CC-BY-4.0`.
