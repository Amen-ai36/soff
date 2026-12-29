"""Generate a separate candidate from the existing A TLS virtual host."""
import sys
from pathlib import Path

MAP = r'''map "$request_method:$request_uri" $m4_read_dest {
    default 127.0.0.1:8080;
    "~^GET:/api/v1/(statistics|works(/[0-9a-f]{64})?)\?scope=dblp-real&simulated=false(&|$)" 127.0.0.1:17644;
}
'''
ORIGINAL = '        proxy_pass http://127.0.0.1:8080;'
PROXY = '''        proxy_pass http://$m4_read_dest;
        error_page 502 = @m4_original;
        gzip_types application/json;
        gzip_vary on;
        gzip_min_length 1024;'''


def candidate(text):
    start = '    location /api/v1/ {'
    end = '    location / {'
    if any(text.count(k)!=1 for k in (start, end, ORIGINAL, 'server {')):
        raise ValueError('unexpected TLS configuration')
    api = text[text.index(start):text.index(end)]
    if not all(k in api for k in ('limit_except GET', 'Cookie ""', 'Authorization ""', 'proxy_hide_header Set-Cookie')):
        raise ValueError('expected read isolation')
    fallback = api.replace(start,'    location @m4_original {')
    return MAP+text.replace(api,api.replace(ORIGINAL,PROXY)+fallback).replace(
        end, end+'\n        gzip_types text/css application/javascript text/javascript;\n        gzip_vary on;')


if __name__=='__main__':
    with Path(sys.argv[2]).open('x') as output:
        output.write(candidate(Path(sys.argv[1]).read_text()))
