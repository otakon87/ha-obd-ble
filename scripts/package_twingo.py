"""Crea lo ZIP locale dalla copia di lavoro, senza dati o dipendenze di test."""

from argparse import ArgumentParser
from json import loads
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = Path("custom_components/obd_ble")


def build(dest: Path) -> None:
    version = loads((ROOT / COMPONENT / "manifest.json").read_text())["version"]
    dest.mkdir(exist_ok=True, parents=True)
    target = dest / f"obd-ble-twingo-{version}.zip"
    files = [
        *component_files(),
        Path("LICENSE"),
        Path("docs/TWINGO_TEST.md"),
        Path("docs/TWINGO_FONTI.md"),
        Path("docs/TWINGO_ADATTATORI.md"),
    ]
    with ZipFile(target, "x", ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(ROOT / path, path)
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {path.as_posix() for path in files}
    print(target)


def component_files():
    for pattern in (
        "*.py",
        "elm/*.py",
        "vehicles/*.py",
        "translations/*.json",
        "frontend/*.js",
        "manifest.json",
        "strings.json",
        "services.yaml",
    ):
        for path in (ROOT / COMPONENT).glob(pattern):
            if path.is_file() and not path.is_symlink():
                yield path.relative_to(ROOT)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    build(parser.parse_args().dest)
