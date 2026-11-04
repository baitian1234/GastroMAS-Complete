from __future__ import annotations

import base64
import hashlib
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

import httpx
import pytest
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def api():
    return (
        importlib.import_module("gastromas_api.inference.input_models"),
        importlib.import_module("gastromas_api.inference.inputs"),
    )


def encoded(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def pdf_bytes(*pages: str, encrypted: bool = False) -> bytes:
    """A real, small PDF with synthetic content, using the production parser."""
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in pages:
        page = writer.add_blank_page(width=300, height=200)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = content
    if encrypted:
        writer.encrypt("synthetic-password")
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_inline_text_preserves_original_unicode_whitespace_and_exact_source_span():
    models, inputs = api()
    original = "  合成记录：未见胸腔积液。\r\n待复核。  "
    result = inputs.extract_text(
        models.TextExtractionRequest(source_id="note-1", source_name="合成记录.txt", text=original)
    )
    assert result.text == original
    assert result.source_id == "note-1"
    assert result.source_name == "合成记录.txt"
    assert result.sha256 == hashlib.sha256(original.encode("utf-8")).hexdigest()
    assert result.byte_length == len(original.encode("utf-8"))
    assert result.page_count is None
    assert result.extractor == "inline"
    assert len(result.segments) == 1
    segment = result.segments[0]
    assert (segment.source_id, segment.page_number, segment.start, segment.end) == (
        "note-1", None, 0, len(original)
    )
    assert segment.text == result.text[segment.start:segment.end]


def test_utf8_upload_preserves_original_text_and_hashes_the_uploaded_bytes():
    models, inputs = api()
    content = "\ufeff合成记录\n第二行".encode("utf-8")
    result = inputs.extract_text(models.TextExtractionRequest(
        source_id="file-1", content_base64=encoded(content), mime_type="text/plain"
    ))
    assert result.text == "\ufeff合成记录\n第二行"
    assert result.extractor == "utf8"
    assert result.sha256 == hashlib.sha256(content).hexdigest()


def test_pdf_extraction_preserves_every_page_and_global_character_offsets():
    models, inputs = api()
    content = pdf_bytes("Synthetic first page.", "No effusion.")
    result = inputs.extract_text(models.TextExtractionRequest(
        source_id="pdf-1", source_name="synthetic.pdf",
        content_base64=encoded(content), mime_type="application/pdf"
    ))
    assert result.text == "Synthetic first page.\n\nNo effusion."
    assert result.page_count == 2
    assert result.extractor == "pypdf"
    assert result.ocr_required_pages == []
    assert result.sha256 == hashlib.sha256(content).hexdigest()
    assert [part.page_number for part in result.segments] == [1, 2]
    assert [part.source_id for part in result.segments] == ["pdf-1", "pdf-1"]
    assert [(part.start, part.end) for part in result.segments] == [(0, 21), (23, 35)]
    for part in result.segments:
        assert result.text[part.start:part.end] == part.text


def test_mixed_pdf_retains_blank_page_position_and_reports_ocr_needed():
    models, inputs = api()
    result = inputs.extract_text(models.TextExtractionRequest(
        source_id="pdf-mixed", content_base64=encoded(pdf_bytes("First", "", "Third")),
        mime_type="application/pdf",
    ))
    assert result.text == "First\n\n\n\nThird"
    assert result.page_count == 3
    assert result.ocr_required_pages == [2]
    assert [part.page_number for part in result.segments] == [1, 2, 3]
    assert result.segments[1].text == ""


@pytest.mark.parametrize(("content", "mime", "code"), [
    (b"\xff\xfeabc", "text/plain", "TEXT_ENCODING_INVALID"),
    (b"\x00binary", "text/plain", "TEXT_ENCODING_INVALID"),
    (b" \t\n", "text/plain", "INPUT_EMPTY"),
    (b"not a PDF", "application/pdf", "PDF_INVALID"),
    (pdf_bytes(""), "application/pdf", "OCR_REQUIRED"),
    (pdf_bytes(), "application/pdf", "INPUT_EMPTY"),
    (pdf_bytes("secret", encrypted=True), "application/pdf", "PDF_ENCRYPTED"),
])
def test_text_file_failures_have_stable_safe_codes(content, mime, code):
    models, inputs = api()
    with pytest.raises(inputs.InputError) as failure:
        inputs.extract_text(models.TextExtractionRequest(
            source_id="source", content_base64=encoded(content), mime_type=mime,
        ))
    assert failure.value.code == code
    assert failure.value.status_code == 422
    assert str(failure.value) == code


@pytest.mark.parametrize("payload", [
    {"source_id": "source"},
    {"source_id": "source", "text": "text", "content_base64": "dGV4dA=="},
    {"source_id": "source", "text": "text", "mime_type": "application/pdf"},
    {"source_id": "source", "path": "/etc/passwd"},
    {"source_id": "source", "url": "https://example.org/file.pdf"},
    {"source_id": "source", "text": "x" * 200_001},
    {"source_id": 123, "text": "text"},
    {"source_id": " ", "text": "text"},
])
def test_text_request_requires_one_bounded_typed_source_with_no_path_or_url(payload):
    models, _ = api()
    with pytest.raises(ValidationError):
        models.TextExtractionRequest.model_validate(payload)


def test_invalid_base64_is_not_treated_as_literal_text():
    models, inputs = api()
    with pytest.raises(inputs.InputError) as failure:
        inputs.extract_text(models.TextExtractionRequest(source_id="source", content_base64="!!!"))
    assert failure.value.code == "INPUT_BASE64_INVALID"


def test_pdf_page_limit_is_enforced_before_extracting_content():
    models, inputs = api()
    with pytest.raises(inputs.InputError) as failure:
        inputs.extract_text(models.TextExtractionRequest(
            source_id="source", mime_type="application/pdf",
            content_base64=encoded(pdf_bytes(*([""] * 101))),
        ))
    assert failure.value.code == "INPUT_TOO_LARGE"
    assert failure.value.status_code == 413


def test_decoded_file_and_text_size_limits_are_applied_independently():
    models, inputs = api()
    for content in (b"a" * (8 * 1024 * 1024 + 1), b"a" * 200_001):
        with pytest.raises(inputs.InputError) as failure:
            inputs.extract_text(models.TextExtractionRequest(
                source_id="source", content_base64=encoded(content),
            ))
        assert failure.value.code == "INPUT_TOO_LARGE"
        assert failure.value.status_code == 413


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


def image_request(models, **overrides):
    return models.ImageInferenceRequest(**{
        "source_id": "synthetic-image", "source_name": "synthetic.png",
        "mime_type": "image/png", "image_base64": encoded(PNG), **overrides,
    })


def image_response(**overrides):
    return {
        "model": "synthetic-model", "model_version": "synthetic-v1",
        "findings": [{"finding_id": "f1", "text": "Synthetic observation",
                      "polarity": "uncertain", "confidence": 0.4}],
        **overrides,
    }


def configured_client(inputs, handler, **overrides):
    return inputs.ImageInferenceClient(**{
        "api_url": "https://images.example.org/infer", "api_key": "test-key",
        "model": "synthetic-model", "allowed_hosts": ("images.example.org",),
        "transport": httpx.MockTransport(handler), **overrides,
    })


def test_image_http_adapter_sends_real_contract_and_stamps_verified_provenance():
    models, inputs = api()
    received = []
    def provider(request):
        received.append(request)
        return httpx.Response(200, json=image_response())
    result = configured_client(inputs, provider).infer(image_request(models))
    assert len(received) == 1
    assert received[0].method == "POST"
    assert str(received[0].url) == "https://images.example.org/infer"
    assert received[0].headers["Authorization"] == "Bearer test-key"
    assert json.loads(received[0].content) == {
        "model": "synthetic-model", "source_id": "synthetic-image",
        "source_name": "synthetic.png", "image_base64": encoded(PNG), "mime_type": "image/png",
    }
    assert result.model == "synthetic-model"
    assert result.model_version == "synthetic-v1"
    assert result.sha256 == hashlib.sha256(PNG).hexdigest()
    assert result.source_id == "synthetic-image"
    assert result.findings[0].source_id == "synthetic-image"
    assert result.findings[0].model_version == "synthetic-v1"
    assert result.findings[0].polarity == "uncertain"
    assert result.findings[0].text == "Synthetic observation"


@pytest.mark.parametrize("overrides", [
    {"model": "different-model"},
    {"model_version": ""},
    {"reasoning_content": "hidden internal text"},
    {"findings": [{"finding_id": "f1", "text": "claim", "polarity": "yes"}]},
    {"findings": [{"finding_id": "f1", "text": "claim", "polarity": "positive", "confidence": 1.1}]},
    {"findings": [{"finding_id": "f1", "text": "claim", "polarity": "positive", "source_id": "other-case"}]},
    {"findings": [{"finding_id": "f1", "text": "a", "polarity": "positive"},
                  {"finding_id": "f1", "text": "b", "polarity": "negative"}]},
])
def test_malformed_image_model_output_is_never_replaced_by_invented_findings(overrides):
    models, inputs = api()
    client = configured_client(inputs, lambda _: httpx.Response(200, json=image_response(**overrides)))
    with pytest.raises(inputs.InputError) as failure:
        client.infer(image_request(models))
    assert failure.value.code == "IMAGE_MODEL_RESPONSE_INVALID"
    assert failure.value.status_code == 502


@pytest.mark.parametrize(("status", "code"), [(302, "IMAGE_MODEL_REQUEST_REJECTED"),
                                              (401, "IMAGE_MODEL_REQUEST_REJECTED"),
                                              (503, "IMAGE_MODEL_UNAVAILABLE")])
def test_image_provider_http_errors_are_sanitized_and_redirects_never_followed(status, code):
    models, inputs = api()
    requests = []
    def provider(request):
        requests.append(request)
        return httpx.Response(status, text="SECRET CLINICAL DATA test-key", headers={
            "Location": "https://untrusted.example.org/steal",
        })
    with pytest.raises(inputs.InputError) as failure:
        configured_client(inputs, provider).infer(image_request(models))
    assert failure.value.code == code
    assert str(failure.value) == code
    assert len(requests) == 1


def test_image_provider_response_and_upload_bytes_are_bounded():
    models, inputs = api()
    client = configured_client(inputs, lambda _: httpx.Response(200, content=b" " * 1_048_577))
    with pytest.raises(inputs.InputError) as failure:
        client.infer(image_request(models))
    assert failure.value.code == "IMAGE_MODEL_RESPONSE_INVALID"
    with pytest.raises(ValidationError):
        image_request(models, image_base64="A" * 11_184_813)


def test_image_provider_compression_is_rejected_before_decompressing_unbounded_output():
    import gzip

    models, inputs = api()
    client = configured_client(inputs, lambda _: httpx.Response(
        200, content=gzip.compress(json.dumps(image_response()).encode()),
        headers={"Content-Encoding": "gzip"},
    ))
    with pytest.raises(inputs.InputError) as failure:
        client.infer(image_request(models))
    assert failure.value.code == "IMAGE_MODEL_RESPONSE_INVALID"


def test_image_model_network_timeout_and_non_json_response_are_safe():
    models, inputs = api()
    def timeout(request):
        raise httpx.ReadTimeout("secret clinical data", request=request)
    with pytest.raises(inputs.InputError) as failure:
        configured_client(inputs, timeout).infer(image_request(models))
    assert str(failure.value) == "IMAGE_MODEL_UNAVAILABLE"
    with pytest.raises(inputs.InputError) as failure:
        configured_client(inputs, lambda _: httpx.Response(200, text="secret clinical data")).infer(
            image_request(models)
        )
    assert str(failure.value) == "IMAGE_MODEL_RESPONSE_INVALID"


@pytest.mark.parametrize(("content", "mime", "code"), [
    (b"not an image", "image/png", "IMAGE_INVALID"),
    (PNG, "image/jpeg", "IMAGE_INVALID"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "IMAGE_INVALID"),
])
def test_invalid_images_are_rejected_before_any_provider_request(content, mime, code):
    models, inputs = api()
    calls = []
    client = configured_client(inputs, lambda request: calls.append(request))
    with pytest.raises(inputs.InputError) as failure:
        client.infer(image_request(models, image_base64=encoded(content), mime_type=mime))
    assert failure.value.code == code
    assert calls == []


@pytest.mark.parametrize("url", [
    "https://untrusted.example.org/infer", "https://user:password@images.example.org/infer",
    "http://images.example.org/infer", "https://images.example.org/infer?key=secret",
    "https://images.example.org/infer#fragment", "file:///etc/passwd",
])
def test_image_endpoint_configuration_rejects_untrusted_or_credential_bearing_urls(url):
    _, inputs = api()
    with pytest.raises(inputs.InputError) as failure:
        configured_client(inputs, lambda _: httpx.Response(200), api_url=url)
    assert failure.value.code == "IMAGE_MODEL_NOT_CONFIGURED"


def test_explicitly_allowlisted_numeric_loopback_may_use_plain_http():
    models, inputs = api()
    client = configured_client(inputs, lambda _: httpx.Response(200, json=image_response()),
                               api_url="http://127.0.0.1:9100/infer", allowed_hosts=("127.0.0.1",))
    assert client.infer(image_request(models)).model_version == "synthetic-v1"


def test_image_model_env_is_disabled_until_explicit_opt_in(monkeypatch):
    models, inputs = api()
    for name in tuple(__import__("os").environ):
        if name.startswith("INFERENCE_IMAGE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("INFERENCE_IMAGE_API_URL", "https://images.example.org/infer")
    monkeypatch.setenv("INFERENCE_IMAGE_API_KEY", "test-key")
    monkeypatch.setenv("INFERENCE_IMAGE_MODEL", "synthetic-model")
    monkeypatch.setenv("INFERENCE_IMAGE_ALLOWED_HOSTS", "images.example.org")
    with pytest.raises(inputs.InputError) as failure:
        inputs.ImageInferenceClient.from_env().infer(image_request(models))
    assert failure.value.code == "IMAGE_MODEL_NOT_CONFIGURED"
    assert failure.value.status_code == 503


def test_enabled_image_model_still_requires_explicit_host_and_complete_config(monkeypatch):
    _, inputs = api()
    for name in tuple(__import__("os").environ):
        if name.startswith("INFERENCE_IMAGE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("INFERENCE_IMAGE_ENABLED", "true")
    with pytest.raises(inputs.InputError) as failure:
        inputs.ImageInferenceClient.from_env()
    assert failure.value.code == "IMAGE_MODEL_NOT_CONFIGURED"


def test_env_configured_adapter_can_call_a_real_loopback_service(monkeypatch):
    models, inputs = api()
    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            response = json.dumps(image_response()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *_args):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("sandbox denies loopback listener; run with local network permission")
    with server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            monkeypatch.setenv("INFERENCE_IMAGE_ENABLED", "true")
            monkeypatch.setenv("INFERENCE_IMAGE_API_URL", f"http://127.0.0.1:{server.server_port}/infer")
            monkeypatch.setenv("INFERENCE_IMAGE_API_KEY", "test-key")
            monkeypatch.setenv("INFERENCE_IMAGE_MODEL", "synthetic-model")
            monkeypatch.setenv("INFERENCE_IMAGE_ALLOWED_HOSTS", "127.0.0.1")
            monkeypatch.setenv("INFERENCE_IMAGE_TIMEOUT_SECONDS", "2")
            result = inputs.ImageInferenceClient.from_env().infer(image_request(models))
            assert result.findings[0].source_id == "synthetic-image"
            assert received[0]["image_base64"] == encoded(PNG)
        finally:
            server.shutdown()
            worker.join(timeout=2)
