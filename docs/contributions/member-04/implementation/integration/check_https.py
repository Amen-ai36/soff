"""Check the ELB root with system trust or the isolated ECS rehearsal with its own certificate."""
import argparse
import http.client
import json
import socket
import ssl
import sys
import time
from urllib.parse import urlsplit

from cloud_load import valid


def target(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.port not in (None, 443)
            or parts.username is not None or parts.password is not None
            or parts.path not in ("", "/") or parts.query or parts.fragment):
        raise ValueError("expected an HTTPS site root on port 443")
    return parts.hostname


def verify(site):
    if site:
        host, port = target(site), 443
        context = ssl.create_default_context()
    else:
        host, port = "localhost", 17444
        context = ssl.create_default_context(cafile="/etc/soff-m4/localhost.crt")
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    conn = http.client.HTTPSConnection(host, port, context=context, timeout=8)

    def fetch(path, marker):
        conn.request("GET", path)
        res = conn.getresponse()
        body = res.read(1048576)
        if res.status != 200 or marker not in body:
            raise ValueError(f"unexpected HTTP {res.status} or content on {path.split('?')[0]}")
        return body

    try:
        conn.connect()
        cert = conn.sock.getpeercert()
        hours = int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) / 3600)
        print("public" if site else "loopback only", conn.sock.version(), "valid hours", hours)
        if hours < 24:
            raise ValueError("renewal required within 24 hours")
        fetch("/", b'src="./src/app.js"')
        fetch("/src/app.js", b"import")
        query = "?scope=dblp-real&simulated=false"
        stats = json.loads(fetch("/api/v1/statistics" + query, b"data_version"))
        page = json.loads(fetch("/api/v1/works" + query + "&page=200000&page_size=5", b"data_version"))
        version = stats["data_version"]
        if (not version.startswith("dblp-real-") or not valid(stats, 0, version)
                or not valid(page, 200000, version)):
            raise ValueError("inconsistent DBLP snapshot")
        print("PASS homepage, script, statistics, page 200000", version)
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--public", metavar="HTTPS_ROOT")
    try:
        verify(parser.parse_args().public)
    except (socket.timeout, ConnectionRefusedError):
        sys.exit("FAIL connection or response timed out or refused")
    except ssl.SSLCertVerificationError as exc:
        sys.exit("FAIL certificate verification: " + exc.verify_message)
    except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
        sys.exit("FAIL " + str(exc))
