"""Write ParaView .pvd files so a run opens as one animation with the correct time.

SPHinXsim writes one <Body>_<time x 1e6>.vtp file per frame, e.g. GlassBody_0002500000.vtp is
t = 2.5. This script writes one <Body>.pvd next to them, which lists all frames of that body.

Usage: python make_pvd.py <run folder>
"""
import re
import sys
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit(__doc__)
folder = Path(sys.argv[1])
if (folder / "output").is_dir():
    folder = folder / "output"

frames = {}
for file in folder.glob("*.vtp"):
    match = re.fullmatch(r"(.+)_(\d+)", file.stem)
    # skip particle relaxation steps (<Body>_ite_<n>.vtp) and internal probe files (__*)
    if match and not match[1].endswith("_ite") and not match[1].startswith("__"):
        frames.setdefault(match[1], []).append((int(match[2]) * 1e-6, file.name))
if not frames:
    sys.exit(f"no .vtp frames found in {folder}")

for body, items in sorted(frames.items()):
    rows = "\n".join(f'    <DataSet timestep="{t:.6f}" file="{name}"/>' for t, name in sorted(items))
    (folder / f"{body}.pvd").write_text(
        '<?xml version="1.0"?>\n<VTKFile type="Collection" version="0.1">\n  <Collection>\n'
        f"{rows}\n  </Collection>\n</VTKFile>\n"
    )
    print(f"{folder / body}.pvd: {len(items)} frames")
