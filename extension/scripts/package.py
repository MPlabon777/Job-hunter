"""Build a zip of the extension that can be installed in Chrome ("Load unpacked").

    python extension/scripts/package.py [--out DIR]

The zip holds one folder, job-hunter-autofill-<version>/, with only what the browser runs:
the manifest, src/, icons/, README.md and INSTALL.txt. Tests and node_modules are left out.
"""

import argparse
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["manifest.json", "README.md", "src", "icons"]

INSTALL = """Job-Hunter Autofill {version}: installing in Chrome (or Edge, Brave)

1. Unzip this file. Keep the folder job-hunter-autofill-{version} somewhere permanent:
   Chrome loads the extension from it every time it starts.
2. Open chrome://extensions (edge://extensions in Edge).
3. Turn on "Developer mode" (top right).
4. Click "Load unpacked" and choose the job-hunter-autofill-{version} folder (the one that
   holds manifest.json).
5. Click the puzzle icon in the toolbar and pin Job-Hunter.
6. Click the Job-Hunter icon, set "Job-Hunter server" to the address of your Job-Hunter API
   (http://localhost:8000 when it runs on this computer), and sign in.

Chrome warns that the extension can "read and change data on all websites": it needs that to
notice job application forms on any site. It only talks to your own Job-Hunter server, and it
never submits an application for you.

Updating to a newer version: unzip the new file over the same folder (or into a new folder
and load that instead), then click the reload arrow on the Job-Hunter card in
chrome://extensions.
"""


def build(out_dir: Path) -> Path:
    version = json.loads((ROOT / "manifest.json").read_text())["version"]
    top = f"job-hunter-autofill-{version}"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{top}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in INCLUDE:
            path = ROOT / name
            files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
            for f in files:
                z.write(f, f"{top}/{f.relative_to(ROOT).as_posix()}")
        z.writestr(f"{top}/INSTALL.txt", INSTALL.format(version=version))
    return target


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    print(build(ap.parse_args().out))
