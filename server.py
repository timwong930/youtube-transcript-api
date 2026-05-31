from __future__ import annotations

import cgi
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable, List, Optional
from urllib.parse import parse_qs, urlparse
from io import BytesIO

from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import YouTubeTranscriptApiException

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video_id(value: str) -> str:
    """Accept either a raw video id or any common YouTube URL shape."""
    value = (value or "").strip()
    if not value:
        raise ValueError("Missing url/video_id")

    if VIDEO_ID_RE.fullmatch(value):
        return value

    parsed = urlparse(value)
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/")

    # Handle URLs like https://www.youtube.com/watch?v=VIDEO_ID
    if parsed.query:
        qs = parse_qs(parsed.query)
        video_id = qs.get("v", [None])[0]
        if video_id and VIDEO_ID_RE.fullmatch(video_id):
            return video_id

    # Handle https://youtu.be/VIDEO_ID and /shorts/VIDEO_ID and /embed/VIDEO_ID
    parts = [p for p in path.split("/") if p]
    if parts:
        if host.endswith("youtu.be"):
            candidate = parts[0]
            if VIDEO_ID_RE.fullmatch(candidate):
                return candidate
        for marker in ("shorts", "embed", "live"):
            if marker in parts:
                idx = parts.index(marker)
                if idx + 1 < len(parts):
                    candidate = parts[idx + 1]
                    if VIDEO_ID_RE.fullmatch(candidate):
                        return candidate

    raise ValueError("Could not extract a valid YouTube video id from the provided URL")


def parse_languages(raw: Optional[object]) -> List[str]:
    if raw is None:
        return ["en"]
    if isinstance(raw, list):
        langs = [str(x).strip() for x in raw if str(x).strip()]
        return langs or ["en"]
    if isinstance(raw, str):
        langs = [part.strip() for part in raw.split(",") if part.strip()]
        return langs or ["en"]
    return ["en"]


def clean_text(snippets: List[dict]) -> str:
    parts: List[str] = []
    for item in snippets:
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        if re.fullmatch(r"[\[(].+[\])]", text) and len(text) <= 32:
            continue
        text = re.sub(r"\s+", " ", text)
        parts.append(text)
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


class TranscriptHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: HTTPStatus, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _read_form(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        ctype = self.headers.get_content_type()
        if ctype == "application/x-www-form-urlencoded":
            parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            return {key: values[0] if len(values) == 1 else values for key, values in parsed.items()}
        if ctype.startswith("multipart/"):
            env = {
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "CONTENT_LENGTH": str(length),
            }
            fs = cgi.FieldStorage(fp=BytesIO(raw), headers=self.headers, environ=env, keep_blank_values=True)
            data = {}
            for key in fs.keys():
                item = fs[key]
                if isinstance(item, list):
                    data[key] = [sub.value for sub in item]
                else:
                    data[key] = item.value
            return data
        return json.loads(raw.decode("utf-8"))

    def log_message(self, fmt: str, *args) -> None:
        # Keep container logs quiet and readable.
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            return self._send_json(HTTPStatus.OK, {"ok": True})

        if parsed.path == "/transcript":
            qs = parse_qs(parsed.query)
            url_or_id = (qs.get("url") or qs.get("video_id") or [""])[0]
            languages = parse_languages((qs.get("languages") or [None])[0])
            preserve_formatting = (qs.get("preserve_formatting") or ["false"])[0].lower() in {"1", "true", "yes", "on"}
            output_format = (qs.get("format") or ["json"])[0].lower()
            return self._handle_transcript(url_or_id, languages, preserve_formatting, output_format)

        if parsed.path in {"/", "/docs"}:
            return self._send_json(
                HTTPStatus.OK,
                {
                    "service": "youtube-transcript-api",
                    "endpoints": {
                        "health": "/health",
                        "transcript": "/transcript?url=https://www.youtube.com/watch?v=VIDEO_ID",
                    },
                    "examples": [
                        "/transcript?url=https://youtu.be/dQw4w9WgXcQ",
                        "/transcript?video_id=dQw4w9WgXcQ&languages=en,de",
                    ],
                },
            )

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/transcript":
            return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

        ctype = self.headers.get_content_type()
        try:
            if ctype == "application/json":
                payload = self._read_json()
            else:
                payload = self._read_form()
        except json.JSONDecodeError:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid request body"})

        url_or_id = str(payload.get("url") or payload.get("video_id") or "")
        languages = parse_languages(payload.get("languages"))
        preserve_formatting = str(payload.get("preserve_formatting", "false")).lower() in {"1", "true", "yes", "on"}
        output_format = str(payload.get("format") or "json").lower()
        return self._handle_transcript(url_or_id, languages, preserve_formatting, output_format)

    def _handle_transcript(self, url_or_id: str, languages: Iterable[str], preserve_formatting: bool, output_format: str = "json"):
        try:
            video_id = extract_video_id(url_or_id)
        except ValueError as exc:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

        try:
            fetched = YouTubeTranscriptApi().fetch(video_id, languages=languages, preserve_formatting=preserve_formatting)
            raw = fetched.to_raw_data()
            transcript_text = "\n".join(item.get("text", "") for item in raw).strip()
            if output_format == "text":
                return self._send_text(HTTPStatus.OK, transcript_text)
            if output_format == "clean":
                return self._send_text(HTTPStatus.OK, clean_text(raw))
            return self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "video_id": video_id,
                    "language": getattr(fetched, "language", None),
                    "language_code": getattr(fetched, "language_code", None),
                    "is_generated": getattr(fetched, "is_generated", None),
                    "count": len(raw),
                    "text": transcript_text,
                    "transcript": raw,
                },
            )
        except YouTubeTranscriptApiException as exc:
            return self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": type(exc).__name__, "message": str(exc)})
        except Exception as exc:
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": type(exc).__name__, "message": str(exc)})


def main() -> None:
    host = "0.0.0.0"
    port = 6000
    server = ThreadingHTTPServer((host, port), TranscriptHandler)
    print(f"youtube-transcript-api service listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
