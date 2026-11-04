"""Bounded, provider-neutral speech-to-text primitives.

The module intentionally has no FastAPI or persistence dependency.  Audio is
validated from its in-memory bytes and the Faster Whisper adapter passes a
``BytesIO`` object to the decoder; it never creates a temporary audio file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from io import BytesIO
from threading import Lock
from typing import Literal, Protocol, TypeAlias, runtime_checkable

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)

from .config import (
    DASHSCOPE_ASR_MODEL_PATTERN,
    DEFAULT_DASHSCOPE_BASE_URL,
    DEFAULT_DASHSCOPE_HOST,
    DEFAULT_DASHSCOPE_MODEL,
    validate_llm_endpoint,
)


SPEECH_PROVIDER_DISABLED = "SPEECH_PROVIDER_DISABLED"
SPEECH_PROVIDER_NOT_CONFIGURED = "SPEECH_PROVIDER_NOT_CONFIGURED"
SPEECH_DEPENDENCY_MISSING = "SPEECH_DEPENDENCY_MISSING"
SPEECH_MODEL_LOAD_FAILED = "SPEECH_MODEL_LOAD_FAILED"
SPEECH_TRANSCRIPTION_FAILED = "SPEECH_TRANSCRIPTION_FAILED"
SPEECH_NO_SPEECH = "SPEECH_NO_SPEECH"
SPEECH_TRANSCRIPT_TOO_LONG = "SPEECH_TRANSCRIPT_TOO_LONG"
SPEECH_AUDIO_INVALID = "SPEECH_AUDIO_INVALID"
SPEECH_AUDIO_TOO_LARGE = "SPEECH_AUDIO_TOO_LARGE"
SPEECH_AUDIO_TOO_LONG = "SPEECH_AUDIO_TOO_LONG"
SPEECH_REQUEST_INVALID = "SPEECH_REQUEST_INVALID"
SPEECH_PROVIDER_BUSY = "SPEECH_PROVIDER_BUSY"

SPEECH_ERROR_CODES = frozenset(
    {
        SPEECH_PROVIDER_DISABLED,
        SPEECH_PROVIDER_NOT_CONFIGURED,
        SPEECH_DEPENDENCY_MISSING,
        SPEECH_MODEL_LOAD_FAILED,
        SPEECH_TRANSCRIPTION_FAILED,
        SPEECH_NO_SPEECH,
        SPEECH_TRANSCRIPT_TOO_LONG,
        SPEECH_AUDIO_INVALID,
        SPEECH_AUDIO_TOO_LARGE,
        SPEECH_AUDIO_TOO_LONG,
        SPEECH_REQUEST_INVALID,
        SPEECH_PROVIDER_BUSY,
    }
)

DEFAULT_MAX_AUDIO_BYTES = 15 * 1024 * 1024
DEFAULT_MAX_DURATION_SECONDS = 60.0
DEFAULT_MAX_TRANSCRIPT_CHARS = 2_000
DEFAULT_QWEN3_ASR_MODEL = "Qwen/Qwen3-ASR-1.7B"
DEFAULT_QWEN3_ASR_REVISION = "7278e1e70fe206f11671096ffdd38061171dd6e5"
DEFAULT_MEDICAL_SPEECH_CONTEXT = (
    "这是患者向医生用带中国地域口音的普通话描述身体不适的录音。"
    "请逐字忠实转写患者原话，不要总结、改写、推测或补充没有说出的信息。"
    "常见症状和医学词汇包括：头晕、头痛、肚子疼、胃痛、腹痛、上腹痛、"
    "下腹痛、右下腹痛、恶心、呕吐、反酸、烧心、腹胀、腹泻、便秘、"
    "便血、黑便、发热、乏力、食欲不振。"
)

AudioFormat: TypeAlias = Literal["webm", "ogg", "mp4", "wav"]
SUPPORTED_AUDIO_MIME_TYPES = frozenset(
    {
        "audio/webm",
        "audio/ogg",
        "audio/mp4",
        "audio/wav",
        "audio/wave",
        "audio/x-wav",
    }
)
_MIME_FORMATS: dict[str, AudioFormat] = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-wav": "wav",
}
_LANGUAGE_PATTERN = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{2,8})*")
_DASHSCOPE_MODEL_PATTERN = re.compile(DASHSCOPE_ASR_MODEL_PATTERN)


class SpeechToTextError(RuntimeError):
    """Stable STT failure that does not disclose audio or provider details."""

    def __init__(self, code: str) -> None:
        self.code = (
            code if code in SPEECH_ERROR_CODES else SPEECH_TRANSCRIPTION_FAILED
        )
        super().__init__(self.code)


class TranscriptionResult(BaseModel):
    """Strict, immutable result shared by every speech provider."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        str_strip_whitespace=False,
        revalidate_instances="always",
    )

    text: str = Field(min_length=1, max_length=DEFAULT_MAX_TRANSCRIPT_CHARS)
    language: str = Field(min_length=2, max_length=32)
    duration_seconds: float = Field(ge=0.0, le=3_600.0)
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=500)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if value != value.strip() or "\x00" in value:
            raise ValueError("transcript must be trimmed text")
        return value

    @field_validator("language")
    @classmethod
    def validate_language(cls, value: str) -> str:
        if _LANGUAGE_PATTERN.fullmatch(value) is None:
            raise ValueError("invalid language tag")
        return value

    @field_validator("duration_seconds", mode="before")
    @classmethod
    def validate_duration(cls, value: object) -> float:
        if type(value) is not float or not math.isfinite(value):
            raise ValueError("duration must be finite")
        return value

    @field_validator("provider", "model")
    @classmethod
    def validate_identifier(cls, value: str) -> str:
        if value != value.strip() or "\x00" in value:
            raise ValueError("invalid provider identifier")
        return value


@runtime_checkable
class SpeechToTextProvider(Protocol):
    """Structural interface used by the HTTP layer and deterministic tests."""

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        """Transcribe one bounded in-memory audio upload."""


def validate_audio_upload(
    audio: bytes,
    mime_type: str,
    *,
    max_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
) -> AudioFormat:
    """Validate the declared MIME and leading container signature.

    The returned format is canonical.  MIME parameters such as
    ``codecs=opus`` are ignored, but the base media type must be allow-listed
    and agree with the byte signature.
    """

    if type(max_bytes) is not int or max_bytes < 1:
        raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)
    if type(audio) is not bytes or not audio:
        raise SpeechToTextError(SPEECH_AUDIO_INVALID)
    if len(audio) > max_bytes:
        raise SpeechToTextError(SPEECH_AUDIO_TOO_LARGE)
    if type(mime_type) is not str:
        raise SpeechToTextError(SPEECH_AUDIO_INVALID)

    declared = mime_type.partition(";")[0].strip().lower()
    expected = _MIME_FORMATS.get(declared)
    actual = _detect_audio_format(audio)
    if expected is None or actual is None or actual != expected:
        raise SpeechToTextError(SPEECH_AUDIO_INVALID)
    return actual


def validate_audio_duration(
    duration_seconds: float | int | None,
    *,
    max_duration_seconds: float,
) -> float | None:
    """Validate optional caller/model duration against a configured bound."""

    if not _valid_positive_real(max_duration_seconds):
        raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)
    if duration_seconds is None:
        return None
    if not _valid_positive_real(duration_seconds):
        raise SpeechToTextError(SPEECH_AUDIO_INVALID)
    normalized = float(duration_seconds)
    if normalized > float(max_duration_seconds):
        raise SpeechToTextError(SPEECH_AUDIO_TOO_LONG)
    return normalized


class DisabledSpeechToTextProvider:
    """Fail-closed provider used when speech recognition is not configured."""

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        del audio, mime_type, language, duration_seconds
        raise SpeechToTextError(SPEECH_PROVIDER_DISABLED)


class DashScopeQwenSpeechProvider:
    """Bounded Beijing DashScope adapter for one completed audio upload."""

    provider_name = "dashscope-qwen"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        base_url: str = DEFAULT_DASHSCOPE_BASE_URL,
        allowed_hosts: tuple[str, ...] = (DEFAULT_DASHSCOPE_HOST,),
        model: str = DEFAULT_DASHSCOPE_MODEL,
        medical_context: str = DEFAULT_MEDICAL_SPEECH_CONTEXT,
        enable_itn: bool = False,
        timeout_seconds: float = 30.0,
        max_attempts: int = 2,
        max_response_bytes: int = 1_048_576,
        max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
        max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
        max_transcript_chars: int = DEFAULT_MAX_TRANSCRIPT_CHARS,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        configured = (
            isinstance(api_key, SecretStr)
            and bool(api_key.get_secret_value())
            and type(model) is str
            and _DASHSCOPE_MODEL_PATTERN.fullmatch(model) is not None
            and type(medical_context) is str
            and bool(medical_context.strip())
            and len(medical_context) <= 4_000
            and "\x00" not in medical_context
            and type(enable_itn) is bool
            and _valid_positive_real(timeout_seconds)
            and float(timeout_seconds) <= 120.0
            and type(max_attempts) is int
            and 1 <= max_attempts <= 3
            and type(max_response_bytes) is int
            and 64 <= max_response_bytes <= 4_194_304
            and type(max_audio_bytes) is int
            and max_audio_bytes >= 1
            and _valid_positive_real(max_duration_seconds)
            and type(max_transcript_chars) is int
            and 1 <= max_transcript_chars <= DEFAULT_MAX_TRANSCRIPT_CHARS
            and callable(sleeper)
        )
        if not configured:
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)
        try:
            normalized_url, safe_host = validate_llm_endpoint(
                base_url,
                allowed_hosts,
            )
        except (TypeError, ValueError):
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED) from None

        self._api_key = api_key
        self._native_asr = model == "qwen-audio-3.0-asr-flash"
        if self._native_asr:
            origin = normalized_url
            for suffix in ("/compatible-mode/v1", "/api/v1"):
                if origin.endswith(suffix):
                    origin = origin[:-len(suffix)]
                    break
            self._endpoint_url = f"{origin}/api/v1/services/aigc/multimodal-generation/generation"
        else:
            self._endpoint_url = f"{normalized_url}/chat/completions"
        self._safe_host = safe_host
        self.model = model
        self.medical_context = medical_context.strip()
        self.enable_itn = enable_itn
        self.timeout_seconds = float(timeout_seconds)
        self.max_attempts = max_attempts
        self.max_response_bytes = max_response_bytes
        self.max_audio_bytes = max_audio_bytes
        self.max_duration_seconds = float(max_duration_seconds)
        self.max_transcript_chars = max_transcript_chars
        self._transport = transport
        self._sleeper = sleeper

    def __repr__(self) -> str:
        return (
            "DashScopeQwenSpeechProvider("
            f"host={self._safe_host!r}, model={self.model!r}, "
            f"max_attempts={self.max_attempts!r})"
        )

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        audio_format = validate_audio_upload(audio, mime_type, max_bytes=self.max_audio_bytes)
        supplied_duration = validate_audio_duration(
            duration_seconds,
            max_duration_seconds=self.max_duration_seconds,
        )
        requested_language = _normalize_requested_language(language)
        media_type = mime_type.partition(";")[0].strip().lower()
        audio_uri = (
            f"data:{media_type};base64,"
            f"{base64.b64encode(audio).decode('ascii')}"
        )
        request_payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.medical_context},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {"data": audio_uri},
                        }
                    ],
                },
            ],
            "stream": False,
            "asr_options": {
                "language": requested_language,
                "enable_itn": self.enable_itn,
            },
        }
        headers = {
            "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        if self._native_asr:
            request_payload = {
                "model": self.model,
                "input": {
                    "messages": [
                        {"role": "user", "content": [{"type": "input_text", "text": self.medical_context[:400]}]},
                        {"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": audio_uri}}]},
                    ]
                },
                "parameters": {"format": audio_format, "language_hints": [requested_language]},
            }
            headers["X-DashScope-SSE"] = "disable"
        last_code = SPEECH_TRANSCRIPTION_FAILED
        client_failed = False
        try:
            client = httpx.Client(
                timeout=httpx.Timeout(self.timeout_seconds),
                transport=self._transport,
                trust_env=False,
                follow_redirects=False,
            )
        except Exception:
            client_failed = True
            client = None
        if client_failed or client is None:
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)

        try:
            with client:
                for attempt in range(self.max_attempts):
                    retryable = False
                    retry_after: str | None = None
                    try:
                        response = client.post(
                            self._endpoint_url,
                            json=request_payload,
                            headers=headers,
                        )
                        status = response.status_code
                        if status in {401, 403}:
                            raise SpeechToTextError(
                                SPEECH_PROVIDER_NOT_CONFIGURED
                            )
                        if status == 429:
                            last_code = SPEECH_PROVIDER_BUSY
                            retryable = True
                            retry_after = response.headers.get("Retry-After")
                        elif 500 <= status <= 599:
                            last_code = SPEECH_TRANSCRIPTION_FAILED
                            retryable = True
                        elif status < 200 or status >= 300:
                            raise SpeechToTextError(SPEECH_REQUEST_INVALID)
                        else:
                            try:
                                result = self._parse_response(
                                    response,
                                    fallback_language=requested_language,
                                    duration_seconds=(
                                        supplied_duration
                                        if supplied_duration is not None
                                        else 0.0
                                    ),
                                )
                            except SpeechToTextError as error:
                                if error.code in {
                                    SPEECH_NO_SPEECH,
                                    SPEECH_TRANSCRIPT_TOO_LONG,
                                }:
                                    raise
                                last_code = error.code
                                retryable = True
                            else:
                                return result
                    except SpeechToTextError:
                        raise
                    except (httpx.TimeoutException, httpx.TransportError):
                        last_code = SPEECH_TRANSCRIPTION_FAILED
                        retryable = True
                    except Exception:
                        raise SpeechToTextError(
                            SPEECH_TRANSCRIPTION_FAILED
                        ) from None

                    if not retryable or attempt >= self.max_attempts - 1:
                        break
                    delay = self._retry_delay(attempt, retry_after)
                    try:
                        self._sleeper(delay)
                    except Exception:
                        break
        finally:
            request_payload = {}
            headers = {}
            audio_uri = ""
        raise SpeechToTextError(last_code)

    def _parse_response(
        self,
        response: httpx.Response,
        *,
        fallback_language: str,
        duration_seconds: float,
    ) -> TranscriptionResult:
        content = response.content
        if not content or len(content) > self.max_response_bytes:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
        try:
            wire = json.loads(content.decode("utf-8"))
            if self._native_asr:
                output = wire["output"]
                text = output["text"]
                sentence = output.get("sentence", {})
                if not isinstance(sentence, dict) or sentence.get("sentence_end", True) is not True:
                    raise ValueError("incomplete native response")
                message = {}
            else:
                choices = wire["choices"]
                choice = choices[0]
                if choice.get("finish_reason", "stop") != "stop":
                    raise ValueError("incomplete response")
                message = choice["message"]
                text = message["content"]
        except (KeyError, IndexError, TypeError, ValueError, UnicodeError):
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None
        if type(text) is not str or "\x00" in text:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
        text = text.strip()
        if not text:
            raise SpeechToTextError(SPEECH_NO_SPEECH)
        if len(text) > self.max_transcript_chars:
            raise SpeechToTextError(SPEECH_TRANSCRIPT_TOO_LONG)
        language = _dashscope_response_language(
            message,
            fallback=fallback_language,
        )
        try:
            return TranscriptionResult(
                text=text,
                language=language,
                duration_seconds=float(duration_seconds),
                provider=self.provider_name,
                model=self.model,
            )
        except ValidationError:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None

    @staticmethod
    def _retry_delay(attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                parsed = float(retry_after.strip())
                if math.isfinite(parsed):
                    return min(max(0.0, parsed), 2.0)
            except ValueError:
                pass
        return min(0.25 * (2**attempt), 2.0)


ModelFactory: TypeAlias = Callable[..., object]
AudioDecoder: TypeAlias = Callable[[bytes, float], tuple[object, int, float]]


class FasterWhisperProvider:
    """Lazy, in-memory adapter for the optional ``faster-whisper`` package."""

    provider_name = "faster-whisper"

    def __init__(
        self,
        *,
        model_size_or_path: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        download_root: str | None = None,
        local_files_only: bool = False,
        beam_size: int = 5,
        vad_filter: bool = True,
        max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
        max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
        max_transcript_chars: int = DEFAULT_MAX_TRANSCRIPT_CHARS,
        model_factory: ModelFactory | None = None,
    ) -> None:
        if (
            type(model_size_or_path) is not str
            or not model_size_or_path.strip()
            or len(model_size_or_path) > 500
            or "\x00" in model_size_or_path
            or type(device) is not str
            or not device.strip()
            or len(device) > 80
            or type(compute_type) is not str
            or not compute_type.strip()
            or len(compute_type) > 80
            or (download_root is not None and (
                type(download_root) is not str
                or not download_root.strip()
                or "\x00" in download_root
            ))
            or type(local_files_only) is not bool
            or type(beam_size) is not int
            or not 1 <= beam_size <= 20
            or type(vad_filter) is not bool
            or type(max_audio_bytes) is not int
            or max_audio_bytes < 1
            or not _valid_positive_real(max_duration_seconds)
            or type(max_transcript_chars) is not int
            or not 1 <= max_transcript_chars <= DEFAULT_MAX_TRANSCRIPT_CHARS
            or (model_factory is not None and not callable(model_factory))
        ):
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)

        self.model_size_or_path = model_size_or_path.strip()
        self.device = device.strip()
        self.compute_type = compute_type.strip()
        self.download_root = None if download_root is None else download_root.strip()
        self.local_files_only = local_files_only
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.max_audio_bytes = max_audio_bytes
        self.max_duration_seconds = float(max_duration_seconds)
        self.max_transcript_chars = max_transcript_chars
        self._model_factory = model_factory
        self._model: object | None = None
        self._model_lock = Lock()

    def __repr__(self) -> str:
        return (
            "FasterWhisperProvider("
            f"model_size_or_path={self.model_size_or_path!r}, "
            f"device={self.device!r}, "
            f"local_files_only={self.local_files_only!r})"
        )

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        validate_audio_upload(
            audio,
            mime_type,
            max_bytes=self.max_audio_bytes,
        )
        supplied_duration = validate_audio_duration(
            duration_seconds,
            max_duration_seconds=self.max_duration_seconds,
        )
        requested_language = _normalize_requested_language(language)
        model = self._load_model()

        try:
            transcribe = getattr(model, "transcribe")
            if not callable(transcribe):
                raise TypeError("model has no transcribe method")
            with BytesIO(audio) as stream:
                segments, information = transcribe(
                    stream,
                    language=requested_language,
                    beam_size=self.beam_size,
                    vad_filter=self.vad_filter,
                )
                effective_duration = _model_duration(
                    information,
                    fallback=supplied_duration,
                    maximum=self.max_duration_seconds,
                )
                text = _collect_transcript(segments)
        except SpeechToTextError:
            raise
        except ImportError:
            raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
        except Exception:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None

        if not text:
            raise SpeechToTextError(SPEECH_NO_SPEECH)
        if len(text) > self.max_transcript_chars:
            raise SpeechToTextError(SPEECH_TRANSCRIPT_TOO_LONG)

        detected_language = _detected_language(
            information,
            fallback=requested_language,
        )
        try:
            return TranscriptionResult(
                text=text,
                language=detected_language,
                duration_seconds=effective_duration,
                provider=self.provider_name,
                model=self.model_size_or_path,
            )
        except ValidationError:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None

    def _load_model(self) -> object:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            factory = self._model_factory
            if factory is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError:
                    raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
                factory = WhisperModel

            options: dict[str, object] = {
                "device": self.device,
                "compute_type": self.compute_type,
                "local_files_only": self.local_files_only,
            }
            if self.download_root is not None:
                options["download_root"] = self.download_root
            try:
                model = factory(self.model_size_or_path, **options)
            except ImportError:
                raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
            except Exception:
                raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED) from None
            if model is None or not callable(getattr(model, "transcribe", None)):
                raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED)
            self._model = model
            return model


class Qwen3AsrProvider:
    """Lazy local Qwen3-ASR adapter tuned for Chinese patient speech.

    Qwen3-ASR explicitly covers Chinese regional accents and dialects.  The
    uploaded audio remains in memory: PyAV decodes it to a 16 kHz mono array
    accepted by the official package, without creating a temporary file.
    """

    provider_name = "qwen3-asr"

    def __init__(
        self,
        *,
        model_size_or_path: str = DEFAULT_QWEN3_ASR_MODEL,
        model_revision: str | None = DEFAULT_QWEN3_ASR_REVISION,
        device: str = "auto",
        compute_type: str = "default",
        medical_context: str = DEFAULT_MEDICAL_SPEECH_CONTEXT,
        max_new_tokens: int = 512,
        max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
        max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
        max_transcript_chars: int = DEFAULT_MAX_TRANSCRIPT_CHARS,
        model_factory: ModelFactory | None = None,
        audio_decoder: AudioDecoder | None = None,
    ) -> None:
        if (
            type(model_size_or_path) is not str
            or not model_size_or_path.strip()
            or len(model_size_or_path) > 500
            or "\x00" in model_size_or_path
            or (
                model_revision is not None
                and (
                    type(model_revision) is not str
                    or re.fullmatch(r"[0-9a-f]{40}", model_revision) is None
                )
            )
            or device not in {"auto", "cpu", "cuda"}
            or compute_type not in {"default", "float16", "bfloat16", "float32"}
            or type(medical_context) is not str
            or not medical_context.strip()
            or len(medical_context) > 4_000
            or "\x00" in medical_context
            or type(max_new_tokens) is not int
            or not 32 <= max_new_tokens <= 2_000
            or type(max_audio_bytes) is not int
            or max_audio_bytes < 1
            or not _valid_positive_real(max_duration_seconds)
            or type(max_transcript_chars) is not int
            or not 1 <= max_transcript_chars <= DEFAULT_MAX_TRANSCRIPT_CHARS
            or (model_factory is not None and not callable(model_factory))
            or (audio_decoder is not None and not callable(audio_decoder))
        ):
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)

        self.model_size_or_path = model_size_or_path.strip()
        self.model_revision = model_revision
        self.device = device
        self.compute_type = compute_type
        self.medical_context = medical_context.strip()
        self.max_new_tokens = max_new_tokens
        self.max_audio_bytes = max_audio_bytes
        self.max_duration_seconds = float(max_duration_seconds)
        self.max_transcript_chars = max_transcript_chars
        self._model_factory = model_factory
        self._audio_decoder = audio_decoder
        self._model: object | None = None
        self._model_lock = Lock()
        self._inference_lock = Lock()

    def __repr__(self) -> str:
        return (
            "Qwen3AsrProvider("
            f"model_size_or_path={self.model_size_or_path!r}, "
            f"device={self.device!r}, compute_type={self.compute_type!r})"
        )

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        validate_audio_upload(audio, mime_type, max_bytes=self.max_audio_bytes)
        validate_audio_duration(
            duration_seconds,
            max_duration_seconds=self.max_duration_seconds,
        )
        requested_language = _normalize_requested_language(language)

        # Reject excess work instead of letting AnyIO queue raw patient audio
        # and decoded PCM behind a single 8 GB development GPU.
        if not self._inference_lock.acquire(blocking=False):
            raise SpeechToTextError(SPEECH_PROVIDER_BUSY)
        try:
            return self._transcribe_exclusive(audio, requested_language)
        finally:
            self._inference_lock.release()

    def _transcribe_exclusive(
        self,
        audio: bytes,
        requested_language: str,
    ) -> TranscriptionResult:
        waveform: object | None = None

        try:
            waveform, sample_rate, effective_duration = self._decode_audio(audio)
            model = self._load_model()
            transcribe = getattr(model, "transcribe")
            if not callable(transcribe):
                raise TypeError("model has no transcribe method")
            results = transcribe(
                audio=(waveform, sample_rate),
                language=_qwen_language_name(requested_language),
                context=self.medical_context,
            )
            result = _single_qwen_result(results)
            text = _qwen_result_text(result)
            detected_language = _qwen_result_language(
                result,
                fallback=requested_language,
            )
        except SpeechToTextError:
            raise
        except ImportError:
            raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
        except Exception:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None
        finally:
            waveform = None

        if not text:
            raise SpeechToTextError(SPEECH_NO_SPEECH)
        if len(text) > self.max_transcript_chars:
            raise SpeechToTextError(SPEECH_TRANSCRIPT_TOO_LONG)
        try:
            return TranscriptionResult(
                text=text,
                language=detected_language,
                duration_seconds=effective_duration,
                provider=self.provider_name,
                model=self.model_size_or_path,
            )
        except ValidationError:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None

    def _decode_audio(self, audio: bytes) -> tuple[object, int, float]:
        decoder = self._audio_decoder or _decode_audio_for_qwen
        try:
            waveform, sample_rate, measured = decoder(
                audio,
                self.max_duration_seconds,
            )
        except SpeechToTextError:
            raise
        except ImportError:
            raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
        except Exception:
            raise SpeechToTextError(SPEECH_AUDIO_INVALID) from None
        if type(sample_rate) is not int or sample_rate <= 0:
            raise SpeechToTextError(SPEECH_AUDIO_INVALID)
        if not _valid_positive_real(measured):
            raise SpeechToTextError(SPEECH_AUDIO_INVALID)
        duration = validate_audio_duration(
            measured,
            max_duration_seconds=self.max_duration_seconds,
        )
        if duration is None:
            raise SpeechToTextError(SPEECH_AUDIO_INVALID)
        return waveform, sample_rate, duration

    def _load_model(self) -> object:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            factory = self._model_factory
            options: dict[str, object]
            if factory is None:
                try:
                    import torch
                    from qwen_asr import Qwen3ASRModel

                    factory = Qwen3ASRModel.from_pretrained
                    cuda_available = bool(torch.cuda.is_available())
                    use_cuda = self.device == "cuda" or (
                        self.device == "auto" and cuda_available
                    )
                    if self.device == "cuda" and not cuda_available:
                        raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED)
                    dtype_name = self.compute_type
                    if dtype_name == "default":
                        supports_bfloat16 = bool(
                            use_cuda
                            and callable(
                                getattr(torch.cuda, "is_bf16_supported", None)
                            )
                            and torch.cuda.is_bf16_supported()
                        )
                        dtype_name = (
                            "bfloat16" if supports_bfloat16
                            else "float16" if use_cuda
                            else "float32"
                        )
                    options = {
                        "device_map": "cuda:0" if use_cuda else "cpu",
                        "dtype": getattr(torch, dtype_name),
                        "max_inference_batch_size": 1,
                        "max_new_tokens": self.max_new_tokens,
                    }
                except SpeechToTextError:
                    raise
                except ImportError:
                    raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
                except Exception:
                    raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED) from None
            else:
                options = {
                    "device": self.device,
                    "compute_type": self.compute_type,
                    "max_inference_batch_size": 1,
                    "max_new_tokens": self.max_new_tokens,
                }
            if self.model_revision is not None:
                options["revision"] = self.model_revision
            try:
                model = factory(self.model_size_or_path, **options)
            except ImportError:
                raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None
            except Exception:
                raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED) from None
            if model is None or not callable(getattr(model, "transcribe", None)):
                raise SpeechToTextError(SPEECH_MODEL_LOAD_FAILED)
            self._model = model
            return model


def _decode_audio_for_qwen(
    audio: bytes,
    maximum: float,
) -> tuple[object, int, float]:
    """Decode in memory to the 16 kHz mono float waveform Qwen accepts."""

    try:
        import av
        import numpy as np
    except ImportError:
        raise SpeechToTextError(SPEECH_DEPENDENCY_MISSING) from None

    try:
        with av.open(BytesIO(audio), mode="r") as container:
            if not container.streams.audio:
                raise SpeechToTextError(SPEECH_AUDIO_INVALID)
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="flt", layout="mono", rate=16_000)
            chunks: list[object] = []
            decoded_samples = 0
            for frame in container.decode(stream):
                for converted in resampler.resample(frame):
                    values = np.asarray(
                        converted.to_ndarray(),
                        dtype=np.float32,
                    ).reshape(-1)
                    if values.size == 0:
                        continue
                    decoded_samples += int(values.size)
                    if decoded_samples / 16_000 > maximum:
                        raise SpeechToTextError(SPEECH_AUDIO_TOO_LONG)
                    chunks.append(values)
            for converted in resampler.resample(None):
                values = np.asarray(
                    converted.to_ndarray(),
                    dtype=np.float32,
                ).reshape(-1)
                if values.size == 0:
                    continue
                decoded_samples += int(values.size)
                if decoded_samples / 16_000 > maximum:
                    raise SpeechToTextError(SPEECH_AUDIO_TOO_LONG)
                chunks.append(values)
    except SpeechToTextError:
        raise
    except Exception:
        raise SpeechToTextError(SPEECH_AUDIO_INVALID) from None
    if not chunks or decoded_samples <= 0:
        raise SpeechToTextError(SPEECH_AUDIO_INVALID)
    waveform = np.concatenate(chunks).astype(np.float32, copy=False)
    return waveform, 16_000, decoded_samples / 16_000


def _single_qwen_result(results: object) -> object:
    if not isinstance(results, (list, tuple)) or len(results) != 1:
        raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
    return results[0]


def _qwen_result_text(result: object) -> str:
    value = getattr(result, "text", None)
    if type(value) is not str or "\x00" in value:
        raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
    return value.strip()


def _qwen_language_name(language: str) -> str:
    return {
        "zh": "Chinese",
        "yue": "Cantonese",
        "en": "English",
        "ja": "Japanese",
        "ko": "Korean",
    }.get(language, language)


def _qwen_result_language(result: object, *, fallback: str) -> str:
    value = getattr(result, "language", None)
    if type(value) is not str:
        return fallback
    normalized = {
        "chinese": "zh",
        "mandarin": "zh",
        "cantonese": "yue",
        "english": "en",
        "japanese": "ja",
        "korean": "ko",
    }.get(value.strip().lower())
    if normalized is not None:
        return normalized
    stripped = value.strip()
    if len(stripped) > 32 or _LANGUAGE_PATTERN.fullmatch(stripped) is None:
        return fallback
    return stripped


def _dashscope_response_language(message: object, *, fallback: str) -> str:
    if not isinstance(message, dict):
        return fallback
    annotations = message.get("annotations")
    if not isinstance(annotations, list):
        return fallback
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        value = annotation.get("language")
        if not isinstance(value, str):
            continue
        normalized = {
            "chinese": "zh",
            "mandarin": "zh",
            "cantonese": "yue",
            "english": "en",
            "japanese": "ja",
            "korean": "ko",
        }.get(value.strip().lower())
        if normalized is not None:
            return normalized
        stripped = value.strip()
        if len(stripped) <= 32 and _LANGUAGE_PATTERN.fullmatch(stripped):
            return stripped
    return fallback


@dataclass(frozen=True, slots=True)
class FakeTranscriptionCall:
    """Non-PHI call metadata captured by the deterministic fake provider."""

    audio_bytes: int
    audio_sha256: str
    mime_type: str
    language: str
    duration_seconds: float | None


FakeResponder: TypeAlias = Callable[
    [bytes, str, str, float | None],
    TranscriptionResult,
]


class FakeSpeechToTextProvider:
    """Deterministic injectable provider for service and HTTP tests."""

    def __init__(
        self,
        result: TranscriptionResult | None = None,
        *,
        error_code: str | None = None,
        responder: FakeResponder | None = None,
        max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
        max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS,
    ) -> None:
        if (
            error_code is not None and error_code not in SPEECH_ERROR_CODES
        ) or (
            error_code is not None and responder is not None
        ) or (
            result is not None and responder is not None
        ) or type(max_audio_bytes) is not int or max_audio_bytes < 1 or not (
            _valid_positive_real(max_duration_seconds)
        ):
            raise SpeechToTextError(SPEECH_PROVIDER_NOT_CONFIGURED)
        self._result = result or TranscriptionResult(
            text="测试主诉",
            language="zh",
            duration_seconds=1.0,
            provider="fake",
            model="deterministic-v1",
        )
        self._error_code = error_code
        self._responder = responder
        self.max_audio_bytes = max_audio_bytes
        self.max_duration_seconds = float(max_duration_seconds)
        self.calls: list[FakeTranscriptionCall] = []

    def transcribe(
        self,
        audio: bytes,
        *,
        mime_type: str,
        language: str = "zh",
        duration_seconds: float | None = None,
    ) -> TranscriptionResult:
        validate_audio_upload(audio, mime_type, max_bytes=self.max_audio_bytes)
        normalized_duration = validate_audio_duration(
            duration_seconds,
            max_duration_seconds=self.max_duration_seconds,
        )
        normalized_language = _normalize_requested_language(language)
        self.calls.append(
            FakeTranscriptionCall(
                audio_bytes=len(audio),
                audio_sha256=hashlib.sha256(audio).hexdigest(),
                mime_type=mime_type.partition(";")[0].strip().lower(),
                language=normalized_language,
                duration_seconds=normalized_duration,
            )
        )
        if self._error_code is not None:
            raise SpeechToTextError(self._error_code)
        if self._responder is None:
            return self._result
        try:
            result = self._responder(
                audio,
                mime_type,
                normalized_language,
                normalized_duration,
            )
        except SpeechToTextError:
            raise
        except Exception:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED) from None
        if not isinstance(result, TranscriptionResult):
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
        return result


def _detect_audio_format(audio: bytes) -> AudioFormat | None:
    if audio.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if audio.startswith(b"OggS"):
        return "ogg"
    if len(audio) >= 12 and audio[4:8] == b"ftyp":
        return "mp4"
    if len(audio) >= 12 and audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "wav"
    return None


def _valid_positive_real(value: object) -> bool:
    if type(value) not in {int, float}:
        return False
    numeric = float(value)
    return math.isfinite(numeric) and numeric > 0.0


def _normalize_requested_language(language: str) -> str:
    if (
        type(language) is not str
        or len(language) > 32
        or _LANGUAGE_PATTERN.fullmatch(language.strip()) is None
    ):
        raise SpeechToTextError(SPEECH_REQUEST_INVALID)
    return language.strip().split("-", 1)[0].lower()


def _model_duration(
    information: object,
    *,
    fallback: float | None,
    maximum: float,
) -> float:
    candidate = getattr(information, "duration", None)
    if not _valid_positive_real(candidate):
        candidate = fallback
    if candidate is None:
        raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
    duration = validate_audio_duration(
        candidate,
        max_duration_seconds=maximum,
    )
    if duration is None:
        raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
    return duration


def _detected_language(information: object, *, fallback: str) -> str:
    candidate = getattr(information, "language", None)
    if type(candidate) is not str:
        return fallback
    stripped = candidate.strip()
    if len(stripped) > 32 or _LANGUAGE_PATTERN.fullmatch(stripped) is None:
        return fallback
    return stripped


def _collect_transcript(segments: Iterable[object]) -> str:
    parts: list[str] = []
    for segment in segments:
        text = getattr(segment, "text", None)
        if type(text) is not str or "\x00" in text:
            raise SpeechToTextError(SPEECH_TRANSCRIPTION_FAILED)
        parts.append(text)
    return "".join(parts).strip()


__all__ = [
    "AudioFormat",
    "DEFAULT_MAX_AUDIO_BYTES",
    "DEFAULT_MAX_DURATION_SECONDS",
    "DEFAULT_MAX_TRANSCRIPT_CHARS",
    "DEFAULT_MEDICAL_SPEECH_CONTEXT",
    "DEFAULT_QWEN3_ASR_MODEL",
    "DEFAULT_QWEN3_ASR_REVISION",
    "DashScopeQwenSpeechProvider",
    "DisabledSpeechToTextProvider",
    "FakeSpeechToTextProvider",
    "FakeTranscriptionCall",
    "FasterWhisperProvider",
    "Qwen3AsrProvider",
    "SPEECH_AUDIO_INVALID",
    "SPEECH_AUDIO_TOO_LARGE",
    "SPEECH_AUDIO_TOO_LONG",
    "SPEECH_DEPENDENCY_MISSING",
    "SPEECH_ERROR_CODES",
    "SPEECH_MODEL_LOAD_FAILED",
    "SPEECH_NO_SPEECH",
    "SPEECH_PROVIDER_DISABLED",
    "SPEECH_PROVIDER_BUSY",
    "SPEECH_PROVIDER_NOT_CONFIGURED",
    "SPEECH_REQUEST_INVALID",
    "SPEECH_TRANSCRIPTION_FAILED",
    "SPEECH_TRANSCRIPT_TOO_LONG",
    "SUPPORTED_AUDIO_MIME_TYPES",
    "SpeechToTextError",
    "SpeechToTextProvider",
    "TranscriptionResult",
    "validate_audio_duration",
    "validate_audio_upload",
]
