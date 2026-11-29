"""Deterministic local web fixtures for crawler tests (no internet)."""

import datetime as dt
import gzip
import ipaddress
import socket
import ssl
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

Reply = tuple[int, dict[str, str], bytes]
Routes = dict[str, Callable[[BaseHTTPRequestHandler], Reply] | Reply]


def html(body: str, title: str = "Page", **headers: str) -> Reply:
    page = f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"
    return 200, {"Content-Type": "text/html; charset=utf-8", **headers}, page.encode()


def redirect(location: str, status: int = 302) -> Reply:
    return status, {"Location": location}, b""


def gzip_bomb(decompressed_bytes: int) -> Reply:
    data = gzip.compress(b"\0" * decompressed_bytes, compresslevel=9)
    return 200, {"Content-Type": "text/html", "Content-Encoding": "gzip"}, data


@contextmanager
def site(routes: Routes, *, tls: bool = False) -> Iterator[int]:
    """Serve `routes` on 127.0.0.1; yields the port. Paths not listed are 404. Requests are
    recorded in routes["__log__"] (a list) when present."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            methods = routes.get("__methods__")
            if isinstance(methods, list):
                methods.append("GET")
            log = routes.get("__log__")
            if isinstance(log, list):
                log.append((self.path, dict(self.headers)))
            entry = routes.get(self.path)
            status, headers, body = (
                (404, {"Content-Type": "text/plain"}, b"not found") if entry is None
                else entry(self) if callable(entry) else entry
            )  # fmt: skip
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if "Content-Length" not in headers and status != 304:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

        def _other(self) -> None:  # any non-GET method: recorded, then refused
            methods = routes.get("__methods__")
            if isinstance(methods, list):
                methods.append(self.command)
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _other  # noqa: N815

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    if tls:
        server.socket = _self_signed().wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _self_signed() -> ssl.SSLContext:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "tls.fixture")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("tls.fixture"),
                       x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    folder = Path(tempfile.mkdtemp())
    (folder / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "k.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))  # fmt: skip
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "c.pem", folder / "k.pem")
    return context


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port
