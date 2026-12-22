"""Build a private, reproducible staging tree; credentials are never included."""

from pathlib import Path
from tarfile import open as tar
import sys
import tempfile
import shutil

here = Path(__file__).resolve().parent
repo = here.parents[4]
with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp)
    for name in ("service", "etl"):
        for p in (repo / name).glob("*.py"):
            dest = out / name / p.name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(p, dest)
    shutil.copyfile(repo / "etl/001_local_etl.sql", out / "etl/001_local_etl.sql")
    shutil.copytree(repo / "etl/fixtures", out / "etl/fixtures")
    for name in (
        "frontend/index.html",
        "frontend/styles.css",
        "integration/demo.py",
        "integration/004_001_demo_state.sql",
        "integration/catalog.py",
        "integration/nginx.conf",
        "integration/soff-m4.service",
    ):
        dest = out / name
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(
            (here.parent / name).read_text(encoding="utf-8"),
            encoding="utf-8",
            newline="\n",
        )
    shutil.copytree(here.parent / "frontend/src", out / "frontend/src")
    (out / "frontend/src/config.js").write_text(
        "export const config={mode:'http',base:'/api/v1',sandbox:true}\n"
    )
    with tar(sys.argv[1], "w:gz") as f:
        for p in sorted(out.rglob("*")):
            if p.is_file():
                f.add(p, arcname=p.relative_to(out).as_posix())
