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
    shutil.copyfile(repo / "service/006_portal.sql", out / "service/006_portal.sql")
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
        "export const config={mode:'http',base:'/api/v1',sandbox:true,defense:true}\n"
    )
    shutil.copyfile(here / "defense.html", out / "frontend/defense.html")
    for folder, config in (
        ("cloud", "{mode:'real',scope:'dblp-real',base:'/sample-api',directory:true,readOnly:true,defense:true}"),
        ("graph", "{mode:'mock',defense:true}"),
        ("samples", "{mode:'real',scope:'openalex-sample',base:'/sample-api',readOnly:true,defense:true}"),
    ):
        target = out / "frontend" / folder
        shutil.copytree(out / "frontend/src", target / "src")
        for name in ("index.html", "styles.css"):
            shutil.copyfile(out / "frontend" / name, target / name)
        (target / "src/config.js").write_text("export const config=" + config + "\n")
    capacity = out / "frontend/capacity"
    capacity.mkdir()
    page = (here / "million.html").read_text(encoding="utf-8")
    page = page.replace('href="/', 'href="./').replace('src="/', 'src="./')
    page = page.replace('<strong class="brand">学术成果分享平台</strong>',
                        '<a href="/defense.html" class="brand">返回答辩首页</a>')
    (capacity / "index.html").write_text(page, encoding="utf-8")
    program = (here / "million.js").read_text(encoding="utf-8")
    (capacity / "million.js").write_text(program.replace("'/catalog?", "'./catalog?"), encoding="utf-8")
    shutil.copyfile(here / "million.css", capacity / "million.css")
    shutil.copyfile(out / "frontend/styles.css", capacity / "styles.css")
    shutil.copyfile(out / "frontend/src/views.js", capacity / "views.js")
    with tar(sys.argv[1], "w:gz") as f:
        for p in sorted(out.rglob("*")):
            if p.is_file():
                f.add(p, arcname=p.relative_to(out).as_posix())
