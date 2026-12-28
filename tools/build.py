"""Package only Cadence source files in a zip application for the project environment."""

from pathlib import Path
from zipfile import ZipFile

target = Path("build/cadence.pyz")
target.parent.mkdir(exist_ok=True)
with ZipFile(target, "w") as archive:
    archive.write("cadence/__main__.py", "__main__.py")
    for module in sorted(Path("cadence").rglob("*.py")):
        archive.write(module)
