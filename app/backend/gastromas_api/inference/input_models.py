"""Bounded, explicit M1 upload contracts; no local paths or fetchable URLs."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_BASE64_CHARS = 4 * ((MAX_UPLOAD_BYTES + 2) // 3)
MAX_TEXT_CHARS = 200_000
MAX_PDF_PAGES = 100
MAX_FINDINGS = 100

SourceId = Annotated[str, Field(min_length=1, max_length=128)]
SourceName = Annotated[str, Field(min_length=1, max_length=256)]
ModelName = Annotated[str, Field(min_length=1, max_length=200)]
ImageMime = Literal["image/png", "image/jpeg", "image/webp"]
Polarity = Literal["positive", "negative", "uncertain"]


class InputContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class SourceContract(InputContract):
    source_id: SourceId
    source_name: SourceName | None = None

    @field_validator("source_id", "source_name")
    @classmethod
    def meaningful_source(cls, value: str | None) -> str | None:
        if value is not None and (
            not value.strip() or any(ord(char) < 32 for char in value)
        ):
            raise ValueError("source metadata must contain printable text")
        return value


class TextExtractionRequest(SourceContract):
    text: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT_CHARS)
    content_base64: str | None = Field(
        default=None, min_length=1, max_length=MAX_BASE64_CHARS
    )
    mime_type: Literal["text/plain", "application/pdf"] = "text/plain"

    @model_validator(mode="after")
    def exactly_one_input(self) -> Self:
        if (self.text is None) == (self.content_base64 is None):
            raise ValueError("provide exactly one of text or content_base64")
        if self.text is not None and self.mime_type != "text/plain":
            raise ValueError("inline text requires text/plain")
        return self


class TextSegment(InputContract):
    """Offsets are Unicode characters in result.text, with an exclusive end."""

    segment_id: str = Field(min_length=1, max_length=180)
    source_id: SourceId
    page_number: int | None = Field(default=None, ge=1, le=MAX_PDF_PAGES)
    text: str = Field(max_length=MAX_TEXT_CHARS)
    start: int = Field(ge=0, le=MAX_TEXT_CHARS)
    end: int = Field(ge=0, le=MAX_TEXT_CHARS)

    @model_validator(mode="after")
    def consistent_offsets(self) -> Self:
        if self.end - self.start != len(self.text):
            raise ValueError("segment offsets must match the text length")
        return self


class TextExtractionResult(SourceContract):
    mime_type: Literal["text/plain", "application/pdf"]
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    byte_length: int = Field(ge=1, le=MAX_UPLOAD_BYTES)
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    page_count: int | None = Field(default=None, ge=1, le=MAX_PDF_PAGES)
    segments: list[TextSegment] = Field(min_length=1, max_length=MAX_PDF_PAGES)
    ocr_required_pages: list[Annotated[int, Field(ge=1, le=MAX_PDF_PAGES)]] = Field(
        default_factory=list, max_length=MAX_PDF_PAGES
    )
    extractor: Literal["inline", "utf8", "pypdf"]


class ImageInferenceRequest(SourceContract):
    image_base64: str = Field(min_length=1, max_length=MAX_BASE64_CHARS)
    mime_type: ImageMime


class ProviderImageFinding(InputContract):
    finding_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    polarity: Polarity
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @field_validator("finding_id", "text")
    @classmethod
    def meaningful_content(cls, value: str) -> str:
        if not value.strip() or "\x00" in value:
            raise ValueError("finding must contain non-empty text")
        return value


class ProviderImageResponse(InputContract):
    """The configured endpoint's JSON response, without trusted provenance."""

    model: ModelName
    model_version: ModelName
    findings: list[ProviderImageFinding] = Field(max_length=MAX_FINDINGS)

    @model_validator(mode="after")
    def unique_findings_and_version(self) -> Self:
        if not self.model.strip() or not self.model_version.strip():
            raise ValueError("model and version are required")
        ids = [finding.finding_id for finding in self.findings]
        if len(set(ids)) != len(ids):
            raise ValueError("finding IDs must be unique")
        return self


class ImageFinding(ProviderImageFinding):
    source_id: SourceId
    model_version: ModelName


class ImageInferenceResult(SourceContract):
    mime_type: ImageMime
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    model: ModelName
    model_version: ModelName
    findings: list[ImageFinding] = Field(max_length=MAX_FINDINGS)
