from __future__ import annotations

import json
import os
import re
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from typing import Iterable, List, Optional
from urllib.parse import parse_qs, urlparse

from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import YouTubeTranscriptApiException

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
YOUTU_BE_HOSTS = {"youtu.be", "www.youtu.be"}
SUPPORTED_FORMATS = {"json", "text", "clean"}
MAX_BODY_BYTES = int(os.getenv("MAX_BODY_BYTES", "1048576"))


def extract_video_id(value: str) -> str:
    """Accept a raw video ID or a supported YouTube URL."""
    value = (value or "").strip()
    if not value:
        raise ValueError("Missing url/video_id")

    if VIDEO_ID_RE.fullmatch(value):
        return value

    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL must use http or https")

    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")

    if host in YOUTUBE_HOSTS:
        query = parse_qs(parsed.query)
        video_id = query.get("v", [None])[0]
        if video_id and VIDEO_ID_RE.fullmatch(video_id):
            return video_id

        parts = [part for part in path.split("/") if part]
        for marker in ("shorts", "embed", "live"):
            if marker in parts:
                index = parts.index(marker)
                if index + 1 < len(parts):
                    candidate = parts[index + 1]
                    if VIDEO_ID_RE.fullmatch(candidate):
                        return candidate

    if host in YOUTU_BE_HOSTS:
        parts = [part for part in path.split("/") if part]
        if parts and VIDEO_ID_RE.fullmatch(parts[0]):
            return parts[0]

    raise ValueError("Could not extract a valid YouTube video id from the provided URL")


def parse_languages(raw: Optional[object]) -> List[str]:
    if raw is None:
        return ["en"]
    if isinstance(raw, list):
        languages = [str(value).strip() for value in raw if str(value).strip()]
        return languages or ["en"]
    if isinstance(raw, str):
        languages = [part.strip() for part in raw.split(",") if part.strip()]
        return languages or ["en"]
    return ["en"]


def clean_text(snippets: List[dict]) -> str:
    parts: List[str] = []
    for item in snippets:
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        if re.fullmatch(r"[\[(].+[\])]", text) and len(text) <= 32:
            continue
        parts.append(re.sub(r"\s+", " ", text))
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def parse_multipart(content_type: str, raw: bytes) -> dict:
    message = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + content_type.encode("utf-8") + b"\r\n\r\n" + raw
    )
    data: dict = {}
    if not message.is_multipart():
        return data

    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        value = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8")
        if name in data:
            data[name] = data[name] if isinstance(data[name], list) else [data[name]]
            data[name].append(value)
        else:
            data[name] = value
    return data


class TranscriptHandler(BaseHTTPRequestHandler):
    server_version = "YouTubeTranscriptAPI/1.0"

    def _send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: HTTPStatus, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise OverflowError("Request body is too large")
        return self.rfile.read(length) if length else b""

    def _read_payload(self) -> dict:
        raw = self._read_body()
        if not raw:
            return {}

        content_type = self.headers.get_content_type()
        if content_type == "application/json":
            return json.loads(raw.decode("utf-8"))
        if content_type == "application/x-www-form-urlencoded":
            parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            return {key: values[0] if len(values) == 1 else values for key, values in parsed.items()}
        if content_type.startswith("multipart/"):
            return parse_multipart(self.headers.get("Content-Type", ""), raw)
        raise ValueError("Unsupported Content-Type")

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.client_address[0]} - {fmt % args}")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            return self._send_json(HTTPStatus.OK, {"ok": True})

        if parsed.path == "/transcript":
            query = parse_qs(parsed.query)
            url_or_id = (query.get("url") or query.get("video_id") or [""])[0]
            languages = parse_languages((query.get("languages") or [None])[0])
            preserve_formatting = (query.get("preserve_formatting") or ["false"])[0].lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
            output_format = (query.get("format") or ["json"])[0].lower()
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
                    "formats": sorted(SUPPORTED_FORMATS),
                    "examples": [
                        "/transcript?url=https://youtu.be/dQw4w9WgXcQ",
                        "/transcript?video_id=dQw4w9WgXcQ&languages=en,de",
                    ],
                },
            )

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/transcript":
            return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

        try:
            payload = self._read_payload()
        except OverflowError as exc:
            return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": str(exc)})
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

        url_or_id = str(payload.get("url") or payload.get("video_id") or "")
        languages = parse_languages(payload.get("languages"))
        preserve_formatting = str(payload.get("preserve_formatting", "false")).lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        output_format = str(payload.get("format") or "json").lower()
        return self._handle_transcript(url_or_id, languages, preserve_formatting, output_format)

    def _handle_transcript(
        self,
        url_or_id: str,
        languages: Iterable[str],
        preserve_formatting: bool,
        output_format: str = "json",
    ) -> None:
        if output_format not in SUPPORTED_FORMATS:
            return self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": f"Unsupported format. Use one of: {', '.join(sorted(SUPPORTED_FORMATS))}"},
            )

        try:
            video_id = extract_video_id(url_or_id)
        except ValueError as exc:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

        try:
            fetched = YouTubeTranscriptApi().fetch(
                video_id,
                languages=list(languages),
                preserve_formatting=preserve_formatting,
            )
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
            return self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"ok": False, "error": type(exc).__name__, "message": "Unable to retrieve transcript from YouTube"},
            )
        except Exception:
            return self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": "InternalServerError", "message": "Unexpected server error"},
            )


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "6000"))
    server = ThreadingHTTPServer((host, port), TranscriptHandler)
    print(f"youtube-transcript-api service listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
