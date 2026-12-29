"""SPEC-M8-JOINT. Authenticated course HTTPS only. No CLI, proxies or retries."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time

from . import bench as b


WAVE = 30
PREFIX = "/b-course"
TRANSPORT = "direct course HTTPS with system certificate and host verification"


def _host(origin):
    # Accept one HTTPS origin only. The caller supplies the approved host separately
    # from the data files. Never use these files to construct the authority.
    b.require(isinstance(origin, str) and re.fullmatch(r"https://[A-Za-z0-9.-]{3,253}", origin),
              "invalid_origin")
    host = origin[8:].lower()
    try:
        address = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        labels = host.split(".")
        b.require(len(labels) >= 2 and re.fullmatch("[a-z]{2,63}", labels[-1])
                  and all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                          for part in labels), "invalid_origin")
    else:
        b.require(address.is_global and not address.is_multicast, "invalid_origin")
    return host


def _tls():
    if os.environ.get("SSLKEYLOGFILE"):
        raise ValueError("TLS key logging must be disabled")
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    if not ctx.check_hostname or ctx.verify_mode != ssl.CERT_REQUIRED or ctx.keylog_filename:
        raise ValueError("strict certificate verification required")
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.hostname_checks_common_name = False
    return ctx


class _Client:
    def __init__(self, profile, origin, username, password):
        self.host = _host(origin)
        b.require(type(username) is str and re.fullmatch("[A-Za-z0-9_.-]{1,64}", username)
                  and type(password) is str and password.isascii() and password.isprintable()
                  and 1 <= len(password.strip()) <= len(password) <= 256, "invalid_identity")
        self.paths = {b.STATUS, b.FIRST, b.STATS}
        self.paths.update(next(b.workload(i, profile.queries))[2] for i in range(len(profile.queries)))
        self.ctx = _tls()
        self._auth = "Basic " + base64.b64encode((username+":"+password).encode("ascii")).decode("ascii")
        self.anonymous_denied = False
        self.closed = threading.Event()

    def clear(self):
        self.closed.set()
        self._auth = None

    def read(self, path, *, anonymous=False):
        b.require(not self.closed.is_set(), "request_blocked")
        if anonymous:
            b.require(path == b.STATUS, "anonymous_path")
        else:
            b.require(self.anonymous_denied, "anonymous_check_required")
            b.require(path in self.paths or re.fullmatch(r"/api/v1/works/W[0-9]{8}", path), "path")
        code = 0
        conn = timer = None
        expired = threading.Event()
        try:
            start = time.monotonic()
            conn = http.client.HTTPSConnection(self.host, 443, timeout=b.TIMEOUT, context=self.ctx)
            conn.set_debuglevel(0)
            conn.connect()
            conn.auto_open = 0
            sock = conn.sock
            peer = sock.getpeercert()
            b.require(self.ctx.check_hostname and self.ctx.verify_mode == ssl.CERT_REQUIRED
                      and sock.server_hostname == self.host and sock.version() in ("TLSv1.2", "TLSv1.3")
                      and peer.get("subjectAltName"), "certificate")

            def expire():
                expired.set()
                self.closed.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            remaining = b.TIMEOUT - (time.monotonic()-start)
            b.require(remaining > 0, "timeout")
            timer = threading.Timer(remaining, expire)
            timer.daemon = True
            timer.start()
            headers = {"Accept": "application/json", "Connection": "close"}
            if not anonymous:
                headers["Authorization"] = self._auth
            b.require(not self.closed.is_set(), "request_blocked")
            conn.request("GET", PREFIX + path, headers=headers)
            resp = conn.getresponse()
            code = resp.status
            b.require(not resp.getheader("Location") and not resp.getheader("Set-Cookie"), "unexpected_headers")
            if anonymous:
                b.require(code == 401 and re.match(r"(?i)^Basic\s+", resp.getheader("WWW-Authenticate") or ""),
                          "anonymous_access")
                self.anonymous_denied = True
                return
            b.require(code == 200, "http_error")
            b.require(resp.headers.get_content_type() == "application/json", "content_type")
            raw = resp.read(b.MAX_BYTES+1)
            b.require(not expired.is_set() and time.monotonic()-start <= b.TIMEOUT, "timeout")
            b.require(len(raw) <= b.MAX_BYTES and not resp.length, "body_length")
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=b.unique)
            b.require(isinstance(data, dict), "response_shape")
            return data
        except b.Stop as exc:
            reason = exc.code
        except ssl.SSLError:
            reason = "tls_failed"
        except TimeoutError:
            reason = "timeout"
        except (OSError, http.client.HTTPException):
            reason = "transport"
        except (ValueError, RecursionError):
            reason = "invalid_json"
        except Exception:
            reason = "client_error"
        finally:
            if timer is not None:
                timer.cancel()
            if conn is not None:
                conn.close()
        self.closed.set()
        raise b.Stop("timeout" if expired.is_set() else reason, code)


def _save(output, report):
    with (output/"summary.json").open("x", encoding="utf8") as fp:
        print(json.dumps(report, indent=2), file=fp)


def run(*, input_dir, freeze_sha256, receipt_sha256, output, origin, username, password,
        allow_network=False, include_wave=False):
    """Only an explicit operator opt-in permits network activity. Never print inputs."""
    b.require(allow_network is True and type(include_wave) is bool, "network_disabled")
    profile = b.inputs(input_dir, freeze_sha256, receipt_sha256)
    output = Path(output)
    b.require(output.is_absolute(), "absolute_output_required")
    client = _Client(profile, origin, username, password)
    report = dict(mode="paced_https", scope="course-internal-only", passed=False)
    try:
        output.mkdir(mode=0o700, exist_ok=False)
        try:
            client.read(b.STATUS, anonymous=True)
            report = b.measure(profile, output, client.read)
        except b.Stop as exc:
            report["failure"] = {"stage": "anonymous", "reason": exc.code, "http": exc.status}
        verified = bool(client.anonymous_denied and report.get("precheck") and report.get("postcheck"))
        report.update(transport=TRANSPORT, https_verified=verified,
                      anonymous_401_verified=client.anonymous_denied, passed=verified and report["passed"])
        _save(output, report)
        if include_wave and report["passed"]:
            # Reuse this exact client and successful prechecks. A report on disk
            # cannot authorize traffic to another target or a second burst.
            time.sleep(65)
            wave = output/"wave"
            wave.mkdir(mode=0o700)
            result = _burst(client, profile, wave)
            _save(wave, result)
            return {"steady": report, "wave": result, "passed": result["passed"]}
        return report
    finally:
        client.clear()


def _burst(client, profile, output):
    """One synchronized wave. No repeats or automatic probes."""
    rel = profile.release
    b.require(client.anonymous_denied and not client.closed.is_set(), "precheck_required")
    barrier = threading.Barrier(WAVE, timeout=b.TIMEOUT)
    lock = threading.Lock()
    rows, stamps = [], set()
    report = dict(mode="one_wave_type_statistics", scope="course-internal-only", transport=TRANSPORT,
                  receipt_sha256=profile.receipt_sha256, freeze_sha256=profile.freeze_sha256, workers=WAVE,
                  anonymous_check="same verified run", started_utc=datetime.now(timezone.utc).isoformat())

    def once(_):
        ok, code, reason = False, 0, "client_error"
        begin = None
        try:
            barrier.wait()
            if client.closed.is_set():
                return
            begin = time.monotonic()
            data = client.read(b.STATS)
            code = 200
            stamp = data.get("updated_at")
            b.verify("stats", data, rel, stamp)
            with lock:
                stamps.add(stamp)
                b.require(len(stamps) == 1, "wrong_snapshot")
            ok = True
        except b.Stop as exc:
            code, reason = exc.status or code, exc.code
        except threading.BrokenBarrierError:
            reason = "start_timeout"
        except Exception:
            pass
        if not ok:
            client.closed.set()
        with lock:
            if not ok:
                report.setdefault("failure", {"reason": reason, "http": code})
            if begin is not None:
                rows.append(dict(op="stats", ok=ok, status=code, start_s=round(begin-start, 5),
                                 ms=round(1000*(time.monotonic()-begin), 3)))

    start = time.monotonic()
    with ThreadPoolExecutor(WAVE) as pool:
        list(pool.map(once, range(WAVE)))
    elapsed = time.monotonic()-start
    with (output/"samples.jsonl").open("x", encoding="utf8") as fp:
        for row in rows:
            print(json.dumps(row), file=fp)
    summary = b.summary(rows, set(), elapsed)
    verified = len(rows) == WAVE and not summary["failures"] and "failure" not in report
    limit = b.P95_LIMIT_MS["stats"]
    report.update(finished_utc=datetime.now(timezone.utc).isoformat(), seconds=summary["seconds"],
                  samples=len(rows), stats=summary["stats"], statuses=summary["statuses"],
                  https_verified=verified, p95_limit_ms=limit,
                  passed=verified and summary["stats"]["p95_ms"] <= limit)
    return report
