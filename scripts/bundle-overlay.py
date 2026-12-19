"""Package the release renderer and local notification resources."""

import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

build = Path("overlay/.build")
app = build / "Devling.app"
contents = app / "Contents"
resources = contents / "Resources"
binary = contents / "MacOS/Devling"
binary.parent.mkdir(parents=True, exist_ok=True)
resources.mkdir(exist_ok=True)
shutil.copy2(build / "pet-overlay", binary.with_suffix(".tmp"))
binary.with_suffix(".tmp").replace(binary)
info = {
    "CFBundleIdentifier": "dev.devling.overlay",
    "CFBundleName": "Devling",
    "CFBundleExecutable": "Devling",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "CFBundleShortVersionString": "1.0",
    "LSUIElement": True,
}
for name in ("Ping", "Glass", "Tink", "Pop"):
    shutil.copyfile(f"/System/Library/Sounds/{name}.aiff", resources / f"{name}.aiff")
config = Path("pet.config.json")
if config.exists():
    pack = Path(json.loads(config.read_text())["pet_dir"])
    frame = next(iter(sorted(pack.glob("clips/waiting/*.png"))), None) or next(
        iter(sorted(pack.glob("clips/idle/*.png"))), None
    )
    if frame:
        with tempfile.TemporaryDirectory() as tmp:
            icons = Path(tmp) / "Devling.iconset"
            icons.mkdir()
            for size in (16, 32, 128, 256, 512):
                for scale in (1, 2):
                    side = str(size * scale)
                    dest = (
                        icons / f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
                    )
                    subprocess.run(
                        ["sips", "-z", side, side, str(frame), "--out", str(dest)],
                        check=True,
                        stdout=subprocess.DEVNULL,
                    )
            subprocess.run(
                [
                    "iconutil",
                    "-c",
                    "icns",
                    str(icons),
                    "-o",
                    str(resources / "Devling.icns"),
                ],
                check=True,
            )
            info["CFBundleIconFile"] = "Devling.icns"
(contents / "Info.plist").write_bytes(plistlib.dumps(info))
signer = build / "signing-identity"
identity = os.getenv("DEVLING_SIGN_IDENTITY") or (
    signer.read_text().strip() if signer.exists() else "-"
)
subprocess.run(
    [
        "codesign",
        "--force",
        "--sign",
        identity,
        str(app),
    ],
    check=True,
)
if identity != "-":
    signer.write_text(identity)
