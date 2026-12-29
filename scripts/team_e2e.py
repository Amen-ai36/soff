"""Exercise the production build against a temporary local backend, then restore to a new empty DB."""
import base64, hashlib, io, json, os, secrets, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from threading import Thread
from urllib.request import urlopen
from PIL import Image
from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from waitress import create_server
from backend_b.db import migrate, open_db, stamp
from backend_b.catalog import publish, fixture_items
from backend_b.identity import add_user
from backend_b.app import create_app

def main(out):
    if not __debug__:
        raise SystemExit("Run without -O")
    base = os.environ["SOFF_TEST_DATABASE_URL"]
    info = conninfo_to_dict(base)
    if (os.environ.get("SOFF_DISPOSABLE") != "yes" or info.get("host") != "127.0.0.1"
        or set(info) - {'user','dbname','port','host'} or os.getenv('PGHOSTADDR') or os.getenv('PGSERVICE')):
        raise SystemExit("Use a disposable local PostgreSQL instance and SOFF_DISPOSABLE=yes.")
    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        raise SystemExit("Install PostgreSQL client tools.")
    root = Path.cwd()
    out.mkdir(parents=True, exist_ok=False)
    assert (root/'frontend/dist/index.html').is_file()
    def snapshot(dsn):
        with open_db(dsn) as db:
            result = {}
            for name in ('work','scholar','release','claim','evidence','claim_evidence','portal','display_selection','audit'):
                rows = db.execute(sql.SQL("SELECT to_jsonb(t)::text AS x FROM {} t ORDER BY 1").format(sql.Identifier(name)))
                result[name] = [r['x'] for r in rows]
            assert db.execute("SELECT count(*) AS n FROM claim WHERE status='APPROVED'").fetchone()['n'] == 1
            assert len(result['work']) == 4 and len(result['portal']) == len(result['evidence']) == 1
            return result
    names = []
    def create():
        name = "team_" + secrets.token_hex(8)
        with connect(base, autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        names.append(name)
        return make_conninfo(base, dbname=name)
    try:
        source = create()
        migrate(source)
        raw = (root/'frontend/src/api/mock/member08-fixture.json').read_text('utf8')
        items, scholars = fixture_items(json.loads(raw))
        pw = secrets.token_urlsafe(23)
        with open_db(source) as db:
            for name, role in [('browser-owner','user'), ('browser-reviewer','admin')]:
                add_user(db, name, pw, role)
            version,real,simulated = publish(db,items,stamp(),scholar_names=scholars)
            assert (real,simulated)==(0,4)
        port = int(os.environ.get('SOFF_TEST_WEB_PORT', '15181'))
        origin = f'http://127.0.0.1:{port}'
        app = create_app(source, origin, demo=True)
        httpd = create_server(app, host='127.0.0.1', port=0, threads=6)
        Thread(target=httpd.run, daemon=True).start()
        image = io.BytesIO()
        Image.new("RGB",(8,8),"#8899aa").save(image,"PNG")
        env = dict(os.environ, SOFF_TEST_WEB_PORT=str(port),SOFF_SHOTS=str(out),
                   SOFF_PNG=base64.b64encode(image.getvalue()).decode(),
                   SOFF_API_TARGET=f'http://127.0.0.1:{httpd.effective_port}')
        web = subprocess.Popen(['node','node_modules/vite/bin/vite.js','preview','--host','127.0.0.1','--port',str(port),'--strictPort'],
                               cwd=root/'frontend',env=env, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            for _ in range(50):
                if web.poll() is not None:
                    raise RuntimeError('Vite preview exited')
                try:
                    with urlopen(origin+'/api/v1/b/catalog-status',timeout=1) as res:
                        if json.load(res)=={'simulation_count':4,'real_count':0}: break
                except OSError:
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError('No test preview')
            subprocess.run(['node',str(Path(__file__).with_name('team_browser.cjs'))],
                           input=pw.encode(), env=env, timeout=100, check=True)
        finally:
            web.terminate()
            web.wait(timeout=10)
            httpd.close()
            app.extensions['source_guard'].close()
        original = snapshot(source)
        target = create()
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/'demo.dump'
            subprocess.run(['pg_dump','--no-password','-Fc','-f',str(f),'-d',source], check=True)
            subprocess.run(['pg_restore','--no-password','--exit-on-error','--single-transaction','-d',target,str(f)],check=True)
            assert snapshot(target)==original
        result = dict(real=real, simulated=simulated, scope="loopback + Vite preview + PostgreSQL; no OBS",
                      interactions=['search','stats','collab:A01-A02:W01','owner upload','reviewer download and approval','portal visibility'],
                      version=version, restored_matches=True, compared_rows={k:len(v) for k,v in original.items()})
        (out/'restore.json').write_text(json.dumps(result,indent=2),encoding='utf8')
        print('PASS pg_dump/pg_restore: all selected rows match')
    finally:
        for name in names:
            with connect(base, autocommit=True) as conn:
                conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))

if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
