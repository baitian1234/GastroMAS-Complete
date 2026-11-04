"""Local text/PDF extraction and an explicitly configured image-model adapter.

Image-model deployment contract: set INFERENCE_IMAGE_ENABLED=true plus
INFERENCE_IMAGE_API_URL, INFERENCE_IMAGE_API_KEY, INFERENCE_IMAGE_MODEL and
INFERENCE_IMAGE_ALLOWED_HOSTS (comma-separated exact hostnames). Optional
INFERENCE_IMAGE_TIMEOUT_SECONDS defaults to 30 (maximum 120).

The endpoint accepts POST JSON {model, source_id, source_name, image_base64,
mime_type} and returns {model, model_version, findings: [{finding_id, text,
polarity, confidence?}]}. Unknown response fields are rejected. The service
attaches the request's source identity and image hash; it never invents findings.
HTTPS is required except for explicitly allowlisted numeric loopback addresses.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import math
import os
import re
import struct
from collections.abc import Sequence
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError
from pypdf import PdfReader

from .input_models import (
    MAX_PDF_PAGES,
    MAX_TEXT_CHARS,
    MAX_UPLOAD_BYTES,
    ImageFinding,
    ImageInferenceRequest,
    ImageInferenceResult,
    ProviderImageResponse,
    TextExtractionRequest,
    TextExtractionResult,
    TextSegment,
)


_ERROR_STATUS = {
    "INPUT_INVALID": 422,
    "INPUT_BASE64_INVALID": 422,
    "INPUT_EMPTY": 422,
    "INPUT_TOO_LARGE": 413,
    "TEXT_ENCODING_INVALID": 422,
    "PDF_INVALID": 422,
    "PDF_ENCRYPTED": 422,
    "OCR_REQUIRED": 422,
    "IMAGE_INVALID": 422,
    "IMAGE_MODEL_NOT_CONFIGURED": 503,
    "IMAGE_MODEL_UNAVAILABLE": 503,
    "IMAGE_MODEL_REQUEST_REJECTED": 502,
    "IMAGE_MODEL_RESPONSE_INVALID": 502,
}
_MAX_PDF_CONTENT_BYTES = 2 * 1024 * 1024
_MAX_RESPONSE_BYTES = 1024 * 1024
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}\Z")


class InputError(RuntimeError):
    """Stable API error, containing no file data, model response or credential."""

    def __init__(self, code: str, status_code: int | None = None) -> None:
        self.code = code if code in _ERROR_STATUS else "INPUT_INVALID"
        self.status_code = (
            _ERROR_STATUS[self.code] if status_code is None else status_code
        )
        super().__init__(self.code)


def _decode_base64(value: str) -> bytes:
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise InputError("INPUT_BASE64_INVALID") from None
    if len(data) > MAX_UPLOAD_BYTES:
        raise InputError("INPUT_TOO_LARGE")
    if not data:
        raise InputError("INPUT_EMPTY")
    return data


def _validate_text(text: str) -> None:
    if len(text) > MAX_TEXT_CHARS:
        raise InputError("INPUT_TOO_LARGE")
    if "\x00" in text:
        raise InputError("TEXT_ENCODING_INVALID")
    if not text.strip():
        raise InputError("INPUT_EMPTY")


def _pdf_pages(data: bytes) -> list[str]:
    if not data.startswith(b"%PDF-"):
        raise InputError("PDF_INVALID")
    try:
        reader = PdfReader(BytesIO(data), strict=True)
        if reader.is_encrypted:
            raise InputError("PDF_ENCRYPTED")
        count = len(reader.pages)
        if count > MAX_PDF_PAGES:
            raise InputError("INPUT_TOO_LARGE")
        if count == 0:
            raise InputError("INPUT_EMPTY")
        pages = []
        size = 0
        for page in reader.pages:
            content = page.get_contents()
            if content is not None and len(content.get_data()) > _MAX_PDF_CONTENT_BYTES:
                raise InputError("INPUT_TOO_LARGE")
            text = page.extract_text()
            size += len(text) + (2 if pages else 0)
            if size > MAX_TEXT_CHARS:
                raise InputError("INPUT_TOO_LARGE")
            pages.append(text)
        if not any(page.strip() for page in pages):
            raise InputError("OCR_REQUIRED")
        return pages
    except InputError:
        raise
    except Exception:
        raise InputError("PDF_INVALID") from None


def extract_text(request: TextExtractionRequest) -> TextExtractionResult:
    """Extract supplied bytes only; source names are metadata, never paths."""
    if not isinstance(request, TextExtractionRequest):
        raise InputError("INPUT_INVALID")
    if request.text is not None:
        try:
            data = request.text.encode("utf-8")
        except UnicodeError:
            raise InputError("TEXT_ENCODING_INVALID") from None
        pages, extractor = [request.text], "inline"
    else:
        data = _decode_base64(request.content_base64 or "")
        if request.mime_type == "application/pdf":
            pages, extractor = _pdf_pages(data), "pypdf"
        else:
            try:
                pages = [data.decode("utf-8", errors="strict")]
            except UnicodeError:
                raise InputError("TEXT_ENCODING_INVALID") from None
            extractor = "utf8"
    text = "\n\n".join(pages)
    _validate_text(text)
    segments = []
    offset = 0
    is_pdf = request.mime_type == "application/pdf"
    for index, page in enumerate(pages, start=1):
        segments.append(
            TextSegment(
                segment_id=f"{request.source_id}:segment:{index}",
                source_id=request.source_id,
                page_number=index if is_pdf else None,
                text=page,
                start=offset,
                end=offset + len(page),
            )
        )
        offset += len(page) + 2
    return TextExtractionResult(
        source_id=request.source_id,
        source_name=request.source_name,
        mime_type=request.mime_type,
        sha256=hashlib.sha256(data).hexdigest(),
        byte_length=len(data),
        text=text,
        page_count=len(pages) if is_pdf else None,
        segments=segments,
        extractor=extractor,
        ocr_required_pages=[
            i for i, page in enumerate(pages, start=1) if is_pdf and not page.strip()
        ],
    )


def _host(value: str) -> str:
    value = value.lower()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(
            _HOST_LABEL.fullmatch(part) for part in value.split(".")
        ):
            raise ValueError("invalid host") from None
        return value


def _endpoint(value: str, allowed_hosts: Sequence[str]) -> str:
    if (
        not value
        or any(char.isspace() or ord(char) < 32 for char in value)
        or "\\" in value
    ):
        raise ValueError("invalid URL")
    if isinstance(allowed_hosts, str) or not 1 <= len(allowed_hosts) <= 20:
        raise ValueError("explicit host list required")
    parsed = urlsplit(value)
    host = _host(parsed.hostname or "")
    port = parsed.port
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or host not in {_host(item) for item in allowed_hosts}
    ):
        raise ValueError("invalid endpoint")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("invalid port")
    if parsed.scheme != "https":
        if parsed.scheme != "http" or not ipaddress.ip_address(host).is_loopback:
            raise ValueError("HTTPS required")
    return value


def _validate_image(data: bytes, mime_type: str) -> None:
    """Check container signatures and required structural markers without decoding pixels."""
    valid = False
    if mime_type == "image/png":
        valid = (
            len(data) >= 45
            and data.startswith(b"\x89PNG\r\n\x1a\n")
            and data[8:16] == b"\x00\x00\x00\rIHDR"
            and all(0 < size <= 30_000 for size in struct.unpack(">II", data[16:24]))
            and data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
        )
    elif mime_type == "image/jpeg":
        valid = (
            len(data) >= 20
            and data.startswith(b"\xff\xd8\xff")
            and data.endswith(b"\xff\xd9")
        )
    elif mime_type == "image/webp":
        valid = (
            len(data) >= 20
            and data.startswith(b"RIFF")
            and data[8:12] == b"WEBP"
            and data[12:16] in {b"VP8 ", b"VP8L", b"VP8X"}
            and int.from_bytes(data[4:8], "little") + 8 == len(data)
        )
    if not valid:
        raise InputError("IMAGE_INVALID")


class ImageInferenceClient:
    """Synchronous, bounded HTTP adapter; construction never contacts a model."""

    def __init__(
        self,
        *,
        api_url: str = "",
        api_key: str | SecretStr = "",
        model: str = "",
        allowed_hosts: Sequence[str] = (),
        enabled: bool = True,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._enabled = enabled
        self._transport = transport
        if not enabled:
            return
        try:
            key = (
                api_key.get_secret_value()
                if isinstance(api_key, SecretStr)
                else api_key
            )
            if (
                not isinstance(key, str)
                or not key
                or len(key) > 4096
                or key != key.strip()
                or any(ord(char) < 33 or ord(char) > 126 for char in key)
                or not _MODEL_NAME.fullmatch(model)
                or type(timeout_seconds) not in {int, float}
                or not math.isfinite(timeout_seconds)
                or not 0 < timeout_seconds <= 120
            ):
                raise ValueError("invalid configuration")
            self._api_url = _endpoint(api_url, allowed_hosts)
            self._api_key = SecretStr(key)
            self._model = model
            self._timeout = float(timeout_seconds)
        except (TypeError, ValueError):
            raise InputError("IMAGE_MODEL_NOT_CONFIGURED") from None

    @classmethod
    def from_env(cls) -> ImageInferenceClient:
        enabled = (
            os.environ.get("INFERENCE_IMAGE_ENABLED", "").strip().lower() == "true"
        )
        if not enabled:
            return cls(enabled=False)
        try:
            timeout = float(os.environ.get("INFERENCE_IMAGE_TIMEOUT_SECONDS", "30"))
        except ValueError:
            raise InputError("IMAGE_MODEL_NOT_CONFIGURED") from None
        return cls(
            api_url=os.environ.get("INFERENCE_IMAGE_API_URL", ""),
            api_key=os.environ.get("INFERENCE_IMAGE_API_KEY", ""),
            model=os.environ.get("INFERENCE_IMAGE_MODEL", ""),
            allowed_hosts=tuple(
                item.strip()
                for item in os.environ.get("INFERENCE_IMAGE_ALLOWED_HOSTS", "").split(
                    ","
                )
            ),
            timeout_seconds=timeout,
        )

    def infer(self, request: ImageInferenceRequest) -> ImageInferenceResult:
        if not self._enabled:
            raise InputError("IMAGE_MODEL_NOT_CONFIGURED")
        if not isinstance(request, ImageInferenceRequest):
            raise InputError("INPUT_INVALID")
        data = _decode_base64(request.image_base64)
        _validate_image(data, request.mime_type)
        payload = request.model_dump()
        payload["model"] = self._model
        try:
            with httpx.Client(
                timeout=self._timeout,
                trust_env=False,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                with client.stream(
                    "POST",
                    self._api_url,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self._api_key.get_secret_value()}",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    if response.status_code >= 500 or response.status_code == 429:
                        raise InputError("IMAGE_MODEL_UNAVAILABLE")
                    if not 200 <= response.status_code < 300:
                        raise InputError("IMAGE_MODEL_REQUEST_REJECTED")
                    # Do not permit compressed provider payloads to bypass the
                    # response bound inside HTTPX's automatic decompressor.
                    if (
                        response.headers.get("content-encoding", "identity").lower()
                        != "identity"
                    ):
                        raise InputError("IMAGE_MODEL_RESPONSE_INVALID")
                    chunks = []
                    size = 0
                    for chunk in response.iter_bytes(chunk_size=64 * 1024):
                        size += len(chunk)
                        if size > _MAX_RESPONSE_BYTES:
                            raise InputError("IMAGE_MODEL_RESPONSE_INVALID")
                        chunks.append(chunk)
            output = ProviderImageResponse.model_validate_json(b"".join(chunks))
            if output.model != self._model:
                raise InputError("IMAGE_MODEL_RESPONSE_INVALID")
        except InputError:
            raise
        except (ValidationError, ValueError):
            raise InputError("IMAGE_MODEL_RESPONSE_INVALID") from None
        except httpx.HTTPError:
            raise InputError("IMAGE_MODEL_UNAVAILABLE") from None
        return ImageInferenceResult(
            source_id=request.source_id,
            source_name=request.source_name,
            mime_type=request.mime_type,
            sha256=hashlib.sha256(data).hexdigest(),
            model=output.model,
            model_version=output.model_version,
            findings=[
                ImageFinding(
                    **finding.model_dump(),
                    source_id=request.source_id,
                    model_version=output.model_version,
                )
                for finding in output.findings
            ],
        )
