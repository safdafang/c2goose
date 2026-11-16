import hashlib
import os
import platform
import shutil
from pathlib import Path
from urllib.request import urlopen

digests = {
    "windows-x64.zip": "87ceb0ff2394e0ac4154b6c6b865c084cadbf236558cc956b114f37d6e619cdb",
    "linux-x64.tar.gz": "559ad7572df89fcd1273512d8679528bcdf876c252ec1f31608d3808b24125b3",
    "macos-arm64.tar.gz": "8ef0b5a864a719bd095b8376bed069d0edc77a0ce8f3cb9d59fdf87291a3a922",
    "macos-x64.tar.gz": "471beefd5787ff96b68c1a059ac4de0973a86a540efda9f2b084b540b5d73db0",
}
system = platform.system()
arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
suffix = (
    {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}[system]
    + "-"
    + arch
    + (".zip" if system == "Windows" else ".tar.gz")
)
filename = "goose-v2026.4-" + suffix
root = Path(os.environ["RUNNER_TEMP"])
archive = root / filename
with urlopen(
    "https://github.com/aardappel/goose/releases/download/v2026.4/" + filename,
    timeout=120,
) as src:
    archive.write_bytes(src.read())
if hashlib.sha256(archive.read_bytes()).hexdigest() != digests[suffix]:
    raise ValueError("Goose release digest mismatch")
dest = root / "goose-sdk"
shutil.unpack_archive(archive, dest)
binary = next(p for p in dest.rglob("goose.exe" if system == "Windows" else "goose") if p.is_file())
with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as f:
    print(binary.parent, file=f)
