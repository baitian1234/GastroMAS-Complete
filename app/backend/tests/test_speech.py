from __future__ import annotations

import hashlib
import wave
from io import BytesIO
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from gastromas_api.speech import (
    DisabledSpeechToTextProvider,
    FakeSpeechToTextProvider,
    FasterWhisperProvider,
    Qwen3AsrProvider,
    SPEECH_AUDIO_INVALID,
    SPEECH_AUDIO_TOO_LARGE,
    SPEECH_AUDIO_TOO_LONG,
    SPEECH_DEPENDENCY_MISSING,
    SPEECH_MODEL_LOAD_FAILED,
    SPEECH_NO_SPEECH,
    SPEECH_PROVIDER_BUSY,
    SPEECH_PROVIDER_DISABLED,
    SPEECH_PROVIDER_NOT_CONFIGURED,
    SPEECH_REQUEST_INVALID,
    SPEECH_TRANSCRIPTION_FAILED,
    SPEECH_TRANSCRIPT_TOO_LONG,
    SpeechToTextError,
    SpeechToTextProvider,
    TranscriptionResult,
    validate_audio_duration,
    validate_audio_upload,
)


WEBM_AUDIO = b"\x1a\x45\xdf\xa3" + b"webm-audio-payload"
OGG_AUDIO = b"OggS" + b"ogg-audio-payload"
MP4_AUDIO = b"\x00\x00\x00\x18ftypisom" + b"mp4-audio-payload"
WAV_AUDIO = b"RIFF\x10\x00\x00\x00WAVE" + b"wav-audio-payload"


def pcm_wav_audio(*, seconds: float = 0.6, sample_rate: int = 8_000) -> bytes:
    stream = BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(b"\x00\x00" * round(seconds * sample_rate))
    return stream.getvalue()


def pyav_webm_opus_audio(*, seconds: float = 0.6, sample_rate: int = 48_000) -> bytes:
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    stream = BytesIO()
    try:
        with av.open(stream, mode="w", format="webm") as container:
            output = container.add_stream("libopus", rate=sample_rate)
            output.layout = "mono"
            count = round(seconds * sample_rate)
            positions = np.arange(count, dtype=np.float64) / sample_rate
            samples = (np.sin(2 * np.pi * 440 * positions) * 12_000).astype(np.int16)
            frame = av.AudioFrame.from_ndarray(
                samples.reshape(1, -1),
                format="s16",
                layout="mono",
            )
            frame.sample_rate = sample_rate
            for packet in output.encode(frame):
                container.mux(packet)
            for packet in output.encode(None):
                container.mux(packet)
    except (LookupError, RuntimeError, ValueError) as error:
        pytest.skip(f"PyAV WebM/Opus encoder unavailable: {type(error).__name__}")
    return stream.getvalue()


def assert_speech_error(code: str, action: object) -> None:
    with pytest.raises(SpeechToTextError) as exc_info:
        assert callable(action)
        action()  # type: ignore[operator]
    assert exc_info.value.code == code
    assert str(exc_info.value) == code


@pytest.mark.parametrize(
    ("audio", "mime_type", "expected"),
    [
        (WEBM_AUDIO, "audio/webm", "webm"),
        (WEBM_AUDIO, "audio/webm; codecs=opus", "webm"),
        (OGG_AUDIO, "audio/ogg", "ogg"),
        (MP4_AUDIO, "audio/mp4", "mp4"),
        (WAV_AUDIO, "audio/wav", "wav"),
        (WAV_AUDIO, "audio/wave", "wav"),
        (WAV_AUDIO, "audio/x-wav", "wav"),
    ],
)
def test_audio_validation_requires_matching_allowlisted_mime_and_signature(
    audio: bytes,
    mime_type: str,
    expected: str,
) -> None:
    assert validate_audio_upload(audio, mime_type) == expected


@pytest.mark.parametrize(
    ("audio", "mime_type"),
    [
        (b"", "audio/webm"),
        (b"not-an-audio-container", "audio/webm"),
        (WEBM_AUDIO, "application/octet-stream"),
        (WEBM_AUDIO, "audio/ogg"),
        (OGG_AUDIO, "audio/webm"),
    ],
)
def test_audio_validation_rejects_empty_unknown_or_mismatched_uploads(
    audio: bytes,
    mime_type: str,
) -> None:
    assert_speech_error(
        SPEECH_AUDIO_INVALID,
        lambda: validate_audio_upload(audio, mime_type),
    )


def test_audio_validation_rejects_oversize_before_provider_loading() -> None:
    assert_speech_error(
        SPEECH_AUDIO_TOO_LARGE,
        lambda: validate_audio_upload(WEBM_AUDIO, "audio/webm", max_bytes=4),
    )
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: validate_audio_upload(WEBM_AUDIO, "audio/webm", max_bytes=0),
    )


def test_duration_validation_is_optional_strict_and_bounded() -> None:
    assert validate_audio_duration(None, max_duration_seconds=60.0) is None
    assert validate_audio_duration(3, max_duration_seconds=60.0) == 3.0
    assert_speech_error(
        SPEECH_AUDIO_INVALID,
        lambda: validate_audio_duration(True, max_duration_seconds=60.0),
    )
    assert_speech_error(
        SPEECH_AUDIO_TOO_LONG,
        lambda: validate_audio_duration(60.1, max_duration_seconds=60.0),
    )


def test_transcription_result_is_strict_frozen_and_forbids_unknown_fields() -> None:
    result = TranscriptionResult(
        text="上腹痛两天",
        language="zh",
        duration_seconds=2.5,
        provider="fake",
        model="deterministic-v1",
    )
    assert result.text == "上腹痛两天"

    with pytest.raises(ValidationError):
        TranscriptionResult.model_validate(
            {
                **result.model_dump(),
                "duration_seconds": 2,
            }
        )
    with pytest.raises(ValidationError):
        TranscriptionResult.model_validate(
            {
                **result.model_dump(),
                "raw_provider_response": {"secret": "must-not-pass"},
            }
        )
    with pytest.raises(ValidationError):
        result.text = "不可修改"  # type: ignore[misc]


class StubWhisperModel:
    def __init__(
        self,
        *,
        texts: tuple[str, ...] = ("我从昨天开始", "上腹部疼痛。"),
        duration: float = 2.75,
        language: str = "zh",
        failure: Exception | None = None,
    ) -> None:
        self.texts = texts
        self.duration = duration
        self.language = language
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def transcribe(
        self,
        source: object,
        *,
        language: str,
        beam_size: int,
        vad_filter: bool,
    ) -> tuple[object, object]:
        assert isinstance(source, BytesIO)
        audio = source.read()
        self.calls.append(
            {
                "source_type": type(source),
                "audio": audio,
                "language": language,
                "beam_size": beam_size,
                "vad_filter": vad_filter,
            }
        )
        if self.failure is not None:
            raise self.failure
        segments = (SimpleNamespace(text=text) for text in self.texts)
        information = SimpleNamespace(
            duration=self.duration,
            language=self.language,
        )
        return segments, information


def test_faster_whisper_is_lazy_reuses_model_and_passes_only_bytesio() -> None:
    model = StubWhisperModel()
    factory_calls: list[tuple[str, dict[str, object]]] = []

    def factory(model_size_or_path: str, **options: object) -> StubWhisperModel:
        factory_calls.append((model_size_or_path, options))
        return model

    provider = FasterWhisperProvider(
        model_size_or_path="small",
        device="cpu",
        compute_type="int8",
        local_files_only=True,
        model_factory=factory,
    )

    assert factory_calls == []
    assert isinstance(provider, SpeechToTextProvider)
    first = provider.transcribe(
        WEBM_AUDIO,
        mime_type="audio/webm;codecs=opus",
        language="zh-CN",
        duration_seconds=2.8,
    )
    second = provider.transcribe(WEBM_AUDIO, mime_type="audio/webm")

    assert len(factory_calls) == 1
    assert factory_calls == [
        (
            "small",
            {
                "device": "cpu",
                "compute_type": "int8",
                "local_files_only": True,
            },
        )
    ]
    assert len(model.calls) == 2
    assert all(call["source_type"] is BytesIO for call in model.calls)
    assert all(call["audio"] == WEBM_AUDIO for call in model.calls)
    assert model.calls[0]["language"] == "zh"
    assert first == second
    assert first.model_dump() == {
        "text": "我从昨天开始上腹部疼痛。",
        "language": "zh",
        "duration_seconds": 2.75,
        "provider": "faster-whisper",
        "model": "small",
    }


def test_invalid_upload_and_reported_duration_fail_before_lazy_model_load() -> None:
    factory_calls = 0

    def factory(_model_size_or_path: str, **_options: object) -> StubWhisperModel:
        nonlocal factory_calls
        factory_calls += 1
        return StubWhisperModel()

    provider = FasterWhisperProvider(model_factory=factory)

    assert_speech_error(
        SPEECH_AUDIO_INVALID,
        lambda: provider.transcribe(b"bad", mime_type="audio/webm"),
    )
    assert_speech_error(
        SPEECH_AUDIO_TOO_LONG,
        lambda: provider.transcribe(
            WEBM_AUDIO,
            mime_type="audio/webm",
            duration_seconds=61.0,
        ),
    )
    assert_speech_error(
        SPEECH_REQUEST_INVALID,
        lambda: provider.transcribe(
            WEBM_AUDIO,
            mime_type="audio/webm",
            language="not a language",
        ),
    )
    assert factory_calls == 0


def test_model_reported_duration_is_enforced_when_caller_omits_duration() -> None:
    provider = FasterWhisperProvider(
        max_duration_seconds=60.0,
        model_factory=lambda *_args, **_kwargs: StubWhisperModel(duration=60.01),
    )

    assert_speech_error(
        SPEECH_AUDIO_TOO_LONG,
        lambda: provider.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )


@pytest.mark.parametrize(
    ("factory", "expected_code"),
    [
        (
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                ImportError("optional dependency absent")
            ),
            SPEECH_DEPENDENCY_MISSING,
        ),
        (
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("model failed to load from a private path")
            ),
            SPEECH_MODEL_LOAD_FAILED,
        ),
        (lambda *_args, **_kwargs: object(), SPEECH_MODEL_LOAD_FAILED),
    ],
)
def test_model_load_failures_are_stable_and_do_not_leak_details(
    factory: object,
    expected_code: str,
) -> None:
    assert callable(factory)
    provider = FasterWhisperProvider(model_factory=factory)  # type: ignore[arg-type]

    assert_speech_error(
        expected_code,
        lambda: provider.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )


def test_inference_failure_is_stable_and_does_not_leak_provider_exception() -> None:
    provider = FasterWhisperProvider(
        model_factory=lambda *_args, **_kwargs: StubWhisperModel(
            failure=RuntimeError("audio payload and internal model path")
        ),
    )

    assert_speech_error(
        SPEECH_TRANSCRIPTION_FAILED,
        lambda: provider.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )


class StubQwenModel:
    def __init__(
        self,
        *,
        text: str = "我头晕，肚子疼，有点恶心",
        language: str = "Chinese",
        failure: Exception | None = None,
    ) -> None:
        self.text = text
        self.language = language
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def transcribe(
        self,
        *,
        audio: object,
        language: str,
        context: str,
    ) -> list[object]:
        self.calls.append(
            {"audio": audio, "language": language, "context": context}
        )
        if self.failure is not None:
            raise self.failure
        return [SimpleNamespace(text=self.text, language=self.language)]


def test_qwen3_asr_is_lazy_reuses_model_and_passes_in_memory_medical_context() -> None:
    model = StubQwenModel()
    factory_calls: list[tuple[str, dict[str, object]]] = []

    def factory(model_size_or_path: str, **options: object) -> StubQwenModel:
        factory_calls.append((model_size_or_path, options))
        return model

    provider = Qwen3AsrProvider(
        model_size_or_path="Qwen/Qwen3-ASR-1.7B",
        device="cuda",
        compute_type="bfloat16",
        model_factory=factory,
        audio_decoder=lambda uploaded, _maximum: (uploaded, 16_000, 2.75),
    )

    assert factory_calls == []
    assert isinstance(provider, SpeechToTextProvider)
    first = provider.transcribe(
        WEBM_AUDIO,
        mime_type="audio/webm; codecs=opus",
        language="zh-CN",
        duration_seconds=2.8,
    )
    second = provider.transcribe(
        WEBM_AUDIO,
        mime_type="audio/webm",
        language="zh-CN",
        duration_seconds=2.8,
    )

    assert len(factory_calls) == 1
    assert factory_calls == [
        (
            "Qwen/Qwen3-ASR-1.7B",
            {
                "device": "cuda",
                "compute_type": "bfloat16",
                "max_inference_batch_size": 1,
                "max_new_tokens": 512,
                "revision": "7278e1e70fe206f11671096ffdd38061171dd6e5",
            },
        )
    ]
    assert len(model.calls) == 2
    assert model.calls[0]["audio"] == (WEBM_AUDIO, 16_000)
    assert model.calls[0]["language"] == "Chinese"
    assert "头晕" in model.calls[0]["context"]
    assert "恶心" in model.calls[0]["context"]
    assert "不要总结" in model.calls[0]["context"]
    assert first == second
    assert first.model_dump() == {
        "text": "我头晕，肚子疼，有点恶心",
        "language": "zh",
        "duration_seconds": 2.75,
        "provider": "qwen3-asr",
        "model": "Qwen/Qwen3-ASR-1.7B",
    }


def test_qwen3_asr_rejects_real_duration_before_loading_model() -> None:
    factory_calls = 0

    def factory(_model_size_or_path: str, **_options: object) -> StubQwenModel:
        nonlocal factory_calls
        factory_calls += 1
        return StubQwenModel()

    provider = Qwen3AsrProvider(
        max_duration_seconds=60,
        model_factory=factory,
        audio_decoder=lambda uploaded, _maximum: (uploaded, 16_000, 60.01),
    )

    assert_speech_error(
        SPEECH_AUDIO_TOO_LONG,
        lambda: provider.transcribe(
            WEBM_AUDIO,
            mime_type="audio/webm",
            duration_seconds=1,
        ),
    )
    assert factory_calls == 0


def test_qwen3_asr_rejects_parallel_gpu_work_without_queueing_audio() -> None:
    provider = Qwen3AsrProvider(
        model_factory=lambda *_args, **_kwargs: StubQwenModel(),
        audio_decoder=lambda uploaded, _maximum: (uploaded, 16_000, 1.0),
    )
    assert provider._inference_lock.acquire(blocking=False)  # noqa: SLF001
    try:
        assert_speech_error(
            SPEECH_PROVIDER_BUSY,
            lambda: provider.transcribe(
                WEBM_AUDIO,
                mime_type="audio/webm",
                duration_seconds=1,
            ),
        )
    finally:
        provider._inference_lock.release()  # noqa: SLF001


def test_qwen3_asr_allows_short_spoken_symptom_for_model_decision() -> None:
    model = StubQwenModel(text="头晕")
    provider = Qwen3AsrProvider(
        model_factory=lambda *_args, **_kwargs: model,
        audio_decoder=lambda uploaded, _maximum: (uploaded, 16_000, 0.2),
    )

    result = provider.transcribe(
        WEBM_AUDIO,
        mime_type="audio/webm",
        duration_seconds=0.2,
    )

    assert result.text == "头晕"
    assert result.duration_seconds == pytest.approx(0.2)


def test_qwen3_asr_rejects_non_commit_model_revision() -> None:
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: Qwen3AsrProvider(model_revision="main"),
    )


def test_qwen3_asr_decodes_browser_audio_to_in_memory_16khz_mono() -> None:
    pytest.importorskip("av")
    model = StubQwenModel()
    provider = Qwen3AsrProvider(
        model_factory=lambda *_args, **_kwargs: model,
    )

    result = provider.transcribe(
        pcm_wav_audio(),
        mime_type="audio/wav",
        duration_seconds=0.6,
    )

    waveform, sample_rate = model.calls[0]["audio"]  # type: ignore[misc]
    assert sample_rate == 16_000
    assert getattr(waveform, "dtype").name == "float32"
    assert 9_500 <= len(waveform) <= 9_700  # type: ignore[arg-type]
    assert result.duration_seconds == pytest.approx(0.6, abs=0.01)


def test_qwen3_asr_decodes_real_media_recorder_webm_opus() -> None:
    model = StubQwenModel()
    provider = Qwen3AsrProvider(
        model_factory=lambda *_args, **_kwargs: model,
    )

    result = provider.transcribe(
        pyav_webm_opus_audio(),
        mime_type="audio/webm;codecs=opus",
        duration_seconds=0.6,
    )

    waveform, sample_rate = model.calls[0]["audio"]  # type: ignore[misc]
    assert sample_rate == 16_000
    assert getattr(waveform, "dtype").name == "float32"
    assert 9_000 <= len(waveform) <= 10_500  # type: ignore[arg-type]
    assert result.duration_seconds == pytest.approx(0.6, abs=0.05)


@pytest.mark.parametrize(
    ("model", "expected_code"),
    [
        (StubQwenModel(text="  "), SPEECH_NO_SPEECH),
        (
            StubQwenModel(failure=RuntimeError("private model and audio details")),
            SPEECH_TRANSCRIPTION_FAILED,
        ),
    ],
)
def test_qwen3_asr_returns_stable_inference_errors(
    model: StubQwenModel,
    expected_code: str,
) -> None:
    provider = Qwen3AsrProvider(
        model_factory=lambda *_args, **_kwargs: model,
        audio_decoder=lambda uploaded, _maximum: (uploaded, 16_000, 1.0),
    )

    assert_speech_error(
        expected_code,
        lambda: provider.transcribe(
            WEBM_AUDIO,
            mime_type="audio/webm",
            duration_seconds=1,
        ),
    )


def test_empty_or_whitespace_segments_are_reported_as_no_speech() -> None:
    provider = FasterWhisperProvider(
        model_factory=lambda *_args, **_kwargs: StubWhisperModel(
            texts=(" ", "\n")
        ),
    )

    assert_speech_error(
        SPEECH_NO_SPEECH,
        lambda: provider.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )


def test_transcript_length_is_bounded_after_all_segments_are_joined() -> None:
    provider = FasterWhisperProvider(
        max_transcript_chars=5,
        model_factory=lambda *_args, **_kwargs: StubWhisperModel(
            texts=("腹痛腹", "痛腹痛")
        ),
    )

    assert_speech_error(
        SPEECH_TRANSCRIPT_TOO_LONG,
        lambda: provider.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )


def test_disabled_provider_fails_closed_without_inspecting_audio() -> None:
    provider = DisabledSpeechToTextProvider()

    assert isinstance(provider, SpeechToTextProvider)
    assert_speech_error(
        SPEECH_PROVIDER_DISABLED,
        lambda: provider.transcribe(b"", mime_type="anything"),
    )


def test_fake_provider_is_deterministic_and_records_only_non_phi_metadata() -> None:
    expected = TranscriptionResult(
        text="反酸伴烧心三天",
        language="zh",
        duration_seconds=3.0,
        provider="fake",
        model="fixture-v1",
    )
    provider = FakeSpeechToTextProvider(expected)

    actual = provider.transcribe(
        OGG_AUDIO,
        mime_type="audio/ogg",
        language="zh-CN",
        duration_seconds=3,
    )

    assert actual is expected
    assert provider.calls == [
        provider.calls[0].__class__(
            audio_bytes=len(OGG_AUDIO),
            audio_sha256=hashlib.sha256(OGG_AUDIO).hexdigest(),
            mime_type="audio/ogg",
            language="zh",
            duration_seconds=3.0,
        )
    ]
    assert not hasattr(provider.calls[0], "audio")


def test_fake_provider_can_inject_stable_errors_or_dynamic_responses() -> None:
    failing = FakeSpeechToTextProvider(error_code=SPEECH_NO_SPEECH)
    assert_speech_error(
        SPEECH_NO_SPEECH,
        lambda: failing.transcribe(WEBM_AUDIO, mime_type="audio/webm"),
    )

    def responder(
        audio: bytes,
        mime_type: str,
        language: str,
        duration_seconds: float | None,
    ) -> TranscriptionResult:
        assert audio == WEBM_AUDIO
        assert mime_type == "audio/webm"
        assert language == "zh"
        assert duration_seconds == 4.0
        return TranscriptionResult(
            text="动态测试主诉",
            language="zh",
            duration_seconds=4.0,
            provider="fake",
            model="callback-v1",
        )

    dynamic = FakeSpeechToTextProvider(responder=responder)
    result = dynamic.transcribe(
        WEBM_AUDIO,
        mime_type="audio/webm",
        duration_seconds=4,
    )
    assert result.text == "动态测试主诉"


def test_invalid_provider_configuration_uses_one_stable_code() -> None:
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: FasterWhisperProvider(model_size_or_path=" "),
    )
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: FasterWhisperProvider(max_duration_seconds=float("nan")),
    )
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: FakeSpeechToTextProvider(error_code="private-provider-error"),
    )
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: Qwen3AsrProvider(compute_type="int8"),  # type: ignore[arg-type]
    )
    assert_speech_error(
        SPEECH_PROVIDER_NOT_CONFIGURED,
        lambda: Qwen3AsrProvider(medical_context=" "),
    )


def test_unknown_error_codes_collapse_to_non_leaking_transcription_failure() -> None:
    error = SpeechToTextError("provider said secret-token-123")

    assert error.code == SPEECH_TRANSCRIPTION_FAILED
    assert str(error) == SPEECH_TRANSCRIPTION_FAILED
