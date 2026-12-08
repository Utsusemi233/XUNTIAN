"""Loopback research viewer. Data stays in the supplied private bundle."""

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse, quote
from urllib.request import url2pathname

from .application import load_bundle, state_at
from .experience import build_research_packet


ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8")}
MATERIAL_TYPES = {".mp4":"video/mp4", ".mp3":"audio/mpeg", ".wav":"audio/wav", ".webp":"image/webp",
                  ".png":"image/png", ".jpg":"image/jpeg", ".pdf":"application/pdf",
                  ".md":"text/plain; charset=utf-8", ".srt":"text/plain; charset=utf-8",
                  ".txt":"text/plain; charset=utf-8", ".json":"application/json; charset=utf-8"}


class ResearchHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, bundle_path, **kwargs):
        self.bundle_path = bundle_path
        super().__init__(*args, **kwargs)

    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def material(self, query):
        # Select only a saved catalog entry; request text is never a filesystem path.
        catalog = load_bundle(self.bundle_path).get("teacher_materials", {})
        teacher = next((t for t in catalog.get("teachers", []) if t["id"] == query.get("teacher", [None])[0]), None)
        if teacher is None:
            raise ValueError("Unknown teacher material catalog")
        index = int(query.get("index", ["-1"])[0])
        if not 0 <= index < len(teacher["materials"]):
            raise ValueError("Unknown material entry")
        path = Path(teacher["materials"][index]["path"])
        if path.suffix.lower() not in MATERIAL_TYPES:
            raise ValueError("Unsupported material type")
        size = path.stat().st_size
        start, end, partial = 0, size-1, False
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                self.respond(416, b"Unsupported range", "text/plain")
                return
            first, last = match.groups()
            start = int(first) if first else max(0, size-int(last))
            end = min(size-1, int(last)) if first and last else size-1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            partial = True
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", MATERIAL_TYPES[path.suffix.lower()])
        self.send_header("Content-Length", str(end-start+1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + quote(path.name))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = end-start+1
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break  # Normal when a media player seeks or closes a tab.
                remaining -= len(chunk)

    def source_media(self, query, kind, extensions):
        bundle = load_bundle(self.bundle_path)
        packet = build_research_packet(query['cutoff'][0], bundle.get('sources', []), [], [])
        source = next((s for s in packet['sources'] if s['id'] == query['id'][0]), None)
        if source is None or source['kind'] != kind:
            raise ValueError('Media source is not visible at this cutoff')
        uri = urlparse(source['source_uri'])
        if uri.scheme != 'file' or uri.netloc not in ('', 'localhost'):
            raise ValueError('Media must be a retained local source')
        path = Path(url2pathname(uri.path))
        if path.suffix.lower() not in extensions:
            raise ValueError('Unsupported media type')
        body = path.read_bytes()
        expected = source['locator'].get('sha256')
        if not expected or hashlib.sha256(body).hexdigest() != expected:
            raise ValueError('Media bytes do not match the retained source')
        self.respond(200, body, MATERIAL_TYPES[path.suffix.lower()])

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ASSETS:
            filename, content_type = ASSETS[url.path]
            self.respond(200, (Path(__file__).resolve().parents[1] / "ui" / filename).read_bytes(), content_type)
        elif url.path == "/api/state":
            try:
                cutoff = parse_qs(url.query).get("cutoff", [None])[0]
                data = state_at(load_bundle(self.bundle_path), cutoff)
                self.respond(200, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")
            except (ValueError, KeyError, OSError) as exc:
                self.respond(400, json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
        elif url.path == "/material":
            try:
                self.material(parse_qs(url.query))
            except (ValueError, KeyError, OSError) as exc:
                self.respond(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        elif url.path in ("/source-image", "/source-audio"):
            try:
                kind, extensions = (('chat_image', ('.jpg', '.png', '.webp')) if url.path == "/source-image"
                                    else ('video_audio_clip', ('.wav',)))
                self.source_media(parse_qs(url.query), kind, extensions)
            except (ValueError, KeyError, OSError) as exc:
                self.respond(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
        else:
            self.respond(404, b"Not found", "text/plain; charset=utf-8")

    def log_message(self, *_args):
        pass


def serve(bundle_path, port=8845):
    load_bundle(bundle_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(ResearchHandler, bundle_path=bundle_path))
    print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "bundle": str(bundle_path)}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
