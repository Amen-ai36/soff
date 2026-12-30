"""Run the course pages locally. No server installation and no shared write endpoints."""
import argparse
import base64
import json
import re
import secrets
import shlex
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
FRONT = HERE.parents[1]/'frontend'
FILES = {'/': HERE/'index.html', '/course.js': HERE/'course.js', '/course.css': HERE/'course.css',
         '/real.js': FRONT/'src/real.js', '/views.js': FRONT/'src/views.js', '/styles.css': FRONT/'styles.css'}
API = re.compile(r'/api/v1/(catalog|statistics(?:/distributions)?|works(?:/[a-f0-9]{64})?)')
# One fixed HTTP origin, no forwarded headers, redirects or credentials.
REMOTE = r"""
import sys, socket, http.client, base64, re
for line in sys.stdin.buffer:
    uri=line.strip().decode('ascii')
    if not re.fullmatch(r'/api/v1/(catalog|statistics|works(?:/[a-f0-9]{64})?)(\?[^#\s]*)?',uri):
        break
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(8)
            s.connect('/run/soff-a-site/app.sock')
            s.sendall(('GET '+uri+' HTTP/1.0\r\nHost: localhost:18082\r\n\r\n').encode('ascii'))
            r=http.client.HTTPResponse(s)
            r.begin()
            body=r.read(2097153)
            if len(body)>2097152 or r.headers.get_content_type()!='application/json':
                raise ValueError
            print(r.status,base64.b64encode(body).decode(),flush=True)
    except Exception:
        print('503 e30=',flush=True)
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,status,body=b'',mime='application/json'):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.send(405)

    def do_GET(self):
        if self.headers.get('Host')!=self.server.address or len(self.path)>4096:
            return self.send(403)
        asset='/' if self.path=='/?dataset=frozen' else self.path
        if asset in FILES:
            mime={'.html':'text/html','.js':'text/javascript','.css':'text/css'}[FILES[asset].suffix]
            return self.send(200,FILES[asset].read_bytes(),mime)
        if self.headers.get('X-Course') != self.server.entry:
            return self.send(403)
        path=urlsplit(self.path).path
        if path=='/api/v1/statistics/distributions' and not self.server.frozen:
            return self.send(404)
        if not API.fullmatch(path) or not self.path.startswith('/api/v1/'):
            return self.send(404)
        try:
            with self.server.lock:
                proc=self.server.proc
                proc.stdin.write(self.path.encode('ascii')+b'\n')
                proc.stdin.flush()
                status,data=proc.stdout.readline().split()
            body=base64.b64decode(data,validate=True)
            if int(status)==200 and path=='/api/v1/catalog':
                body=json.dumps({'metadata':json.loads(body)['metadata']}).encode()
        except (OSError,ValueError,KeyError):
            return self.send(503,b'{}')
        self.send(int(status),body)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('host')
    parser.add_argument('--test',action='store_true')
    parser.add_argument('--frozen',action='store_true')
    args=parser.parse_args()
    if not re.fullmatch(r'[\w@.-]+',args.host) or args.host.startswith('-'):
        parser.error('invalid SSH alias')
    command='runuser -u soff-a-site -- /usr/bin/python3 -u -B -c '+shlex.quote(REMOTE)
    if args.frozen:
        command='runuser -u soff-m415 -- /usr/bin/python3 -B /opt/soff-m4-freeze15/frozen.py'
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        server.address='127.0.0.1:'+str(server.server_port)
        server.entry=secrets.token_urlsafe(30)
        server.frozen=args.frozen
        server.lock=threading.Lock()
        server.proc=subprocess.Popen(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
            '-o','ConnectTimeout=8','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=2',
            args.host,command],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            url='http://'+server.address+('/?dataset=frozen' if args.frozen else '/')+'#open/'+server.entry
            if args.test:
                print(url,flush=True)
            else:
                webbrowser.open(url)
                print('课程只读联调已启动，演示结束后关闭窗口。')
            server.serve_forever()
        finally:
            server.proc.terminate()
            server.proc.wait(timeout=5)


if __name__=='__main__':
    main()
