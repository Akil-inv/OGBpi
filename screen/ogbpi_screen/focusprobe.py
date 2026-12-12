"""Print the full-size focus measure of some photos, to set SOFT_EDGE from real ones.

    sudo PYTHONPATH=/opt/ogbpi/screen python3 -m ogbpi_screen.focusprobe [pattern ...]

Read-only. Patterns are globs under the vault (default: every photo of the newest backup).
For each photo: the AF point, then the edge width (px) and how many clear edges were
found, for a few settings: reach (px each side of an edge) and minimum contrast (0-255).
"""

import glob
import os
import sys

from . import imagecheck as ic

VAULT = "/run/ogbpi/mnt/vault"
PHOTO = (".jpg", ".jpeg") + ic.RAW_EXT
SETTINGS = [(8, 40), (8, 20), (16, 20), (32, 20)]


def main(argv):
    pats = argv or [sorted(glob.glob(os.path.join(VAULT, "DUMPS", "*")))[-1] + "/**/*"]
    files = sorted({f for p in pats for f in glob.glob(os.path.join(VAULT, p), recursive=True)
                    if f.lower().endswith(PHOTO) and not os.path.basename(f).startswith("._")})
    print("settings (reach px, min contrast):", SETTINGS)
    af = ic.af_points(files)
    np = ic._np()
    for f in files:
        g, big = ic.grey(f, full=True)
        if g is None:
            print(os.path.basename(f), "no preview")
            continue
        y0, y1, x0, x1, from_af = ic.focus_box(g, af.get(f))
        sx, sy = big.size[0] / g.shape[1], big.size[1] / g.shape[0]
        r = np.asarray(big.crop((int(x0 * sx), int(y0 * sy), int(x1 * sx), int(y1 * sy))), dtype=np.float32)
        res = [ic.edge_width(r, reach=a, min_contrast=c, counts=True) for a, c in SETTINGS]
        where = "AF %.2f,%.2f" % af[f] if from_af else "no AF, sharpest area"
        print(f"{os.path.basename(f):14} {big.size[0]}x{big.size[1]} {where:16}",
              "  ".join(f"{w if w else '-'}/{n}" for w, n in res))


if __name__ == "__main__":
    main(sys.argv[1:])
