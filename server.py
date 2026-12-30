"""Cadence's loopback-only browser interface. No web framework or npm required."""
import argparse
import errno
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import re
import tempfile
import threading
import urllib.parse
import webbrowser

from exports import export_file
from library import Conflict, HOME, Library, ROOT

WEB = ROOT / "web"
PORT = 8765


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_data(self, data, mime="application/json; charset=utf-8", status=200, **headers):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
                         "style-src 'self' 'unsafe-inline'; media-src 'self' blob:")
        super().end_headers()

    def respond(self, data, status=200):
        self.send_data(json.dumps(data, ensure_ascii=False).encode(), status=status)

    def stream(self, f, mime, download=None):
        size = f.seek(0, 2)
        start, stop = 0, size
        rng = self.headers.get("Range")
        if rng and not download:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", rng)
            if not match or not any(match.groups()):
                return self.send_data(b"", status=416)
            a, b = match.groups()
            start = int(a) if a else max(0, size - int(b))
            stop = min(int(b) + 1, size) if b and a else size
            if start >= stop:
                return self.send_data(b"", status=416, **{"Content-Range": f"bytes */{size}"})
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{stop-1}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(stop - start))
        if download:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(download))
        else:
            self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        f.seek(start)
        left = stop - start
        while left:
            buf = f.read(min(1024**2, left))
            if not buf:
                break
            self.wfile.write(buf)
            left -= len(buf)

    def request_data(self, n):
        if n <= 0 or n > 64 * 1024**2:
            raise ValueError("Invalid request size.")
        data = json.loads(self.rfile.read(n))
        if not isinstance(data, dict):
            raise ValueError("Expected a project.")
        return data

    def dispatch(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}") or (
                origin and origin != "http://" + host) or (self.path != "/" and self.headers.get("Sec-Fetch-Site") == "cross-site") or (
                self.command == "POST" and self.headers.get("X-Cadence") != "1"):
            return self.respond({"error": "Open Cadence using its local address."}, 403)
        library = self.server.library
        path = urllib.parse.urlsplit(self.path).path
        match = re.fullmatch(r"/api/projects/([a-f0-9]{32})(/audio)?", path)
        if self.command == "GET":
            if path == "/api/projects":
                return self.respond(library.listing())
            if path == "/api/ping":
                return self.respond("Cadence")
            if match:
                p = library.read(match[1])
                if match[2]:
                    with (library.root / p["id"] / "playback.wav").open("rb") as f:
                        return self.stream(f, "audio/wav")
                return self.respond(p)
            if path == "/":
                path = "/index.html"
            if re.fullmatch(r"/[a-zA-Z0-9_.-]+", path) and (WEB / path[1:]).is_file():
                mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
                if path.endswith(".js"):
                    mime = "text/javascript"
                return self.send_data((WEB / path[1:]).read_bytes(), mime)
        if self.command == "POST":
            size = int(self.headers.get("Content-Length", 0))
            upload = re.fullmatch(r"/api/imports/([a-f0-9]{32})", path)
            if upload or path == "/api/projects":
                n = int(self.headers.get("X-Metadata-Length", 0))
                if n >= size:
                    raise ValueError("The upload is empty. Select the file again.")
                # Backups are self-contained. Receive the exact file bytes directly.
                # Keep the original framed endpoint for older tabs and API clients.
                info = {"ext": "cadence"} if upload and not n else self.request_data(n)
                project = library.upload(info, self.rfile, size - n, upload[1] if upload else None)
                return self.respond({"id": project["id"]} if upload else project, 201)
            data = self.request_data(size)
            if match and not match[2]:
                return self.respond(library.change(match[1], data))
            if path == "/api/export" and data["ids"]:
                with tempfile.TemporaryFile(dir=library.root) as f:
                    with library.lock:
                        projects = [library.read(i) for i in dict.fromkeys(data["ids"])]
                        if len(projects) == 1 and data.get("revision", projects[0]["revision"]) != projects[0]["revision"]:
                            raise Conflict("This project changed in another tab. Open it from Library before saving a copy.")
                        name = export_file(f, library.root, projects, data["format"], data.get("grouped", False))
                    return self.stream(f, "application/octet-stream", name)
        self.respond({"error": "File not found."}, 404)

    def do_GET(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except FileNotFoundError:
            self.respond({"error": "File not found. Reopen your library."}, 404)
        except Conflict as e:
            self.respond({"error": str(e)}, 409)
        except ValueError as e:
            self.respond({"error": str(e)}, 400)
        except (KeyError, TypeError, OverflowError, AttributeError):
            self.respond({"error": "Check the file and try again."}, 400)
        except OSError as e:
            if e.errno == errno.ENOSPC:
                self.respond({"error": "There isn’t enough space. Free some disk space and try again."}, 507)
            else:
                self.respond({"error": f"Could not access local storage. {e.strerror}"}, 500)
        except Exception:
            # A malformed upload should still produce a readable HTTP response.
            self.log_error("Unexpected Cadence request failure on %s", self.command)
            self.respond({"error": "Cadence couldn’t finish this request. Check the file and try again."}, 500)

    do_POST = do_GET


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    addr = ("127.0.0.1", args.port)
    url = "http://%s:%d/" % addr
    try:
        server = ThreadingHTTPServer(addr, Handler)
    except OSError:
        try:
            check = http.client.HTTPConnection(*addr, timeout=2)
            check.request("GET", "/api/ping")
            existing = check.getresponse().read(128) == b'"Cadence"'
            check.close()
        except (OSError, http.client.HTTPException):
            existing = False
        if existing and args.open:
            webbrowser.open(url)
            return
        raise SystemExit(f"Port {args.port} is in use. Close the other app, or use --port with a different number.")
    server.library = Library(HOME / "projects")
    print(f"Cadence is running at {url}\nKeep this window open. Press Ctrl+C to stop.", flush=True)
    if args.open:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if server.library.engine:
            server.library.engine[0].terminate()


if __name__ == "__main__":
    main()
