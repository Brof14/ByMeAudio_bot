import pytest

from app.transcription import AudioTooLong, Transcriber, TranscriptionError


def test_text_from_words_preserves_repetitions_and_joining():
    words = [
        {"text": "Нет,"},
        {"text": "нет,"},
        {"text": "нет."},
        {"text": "中", "join": True},
        {"text": "文", "join": True},
    ]
    assert Transcriber.text_from_words(words) == "Нет, нет, нет.中文"


def test_duration_from_pcm_uses_16khz_float32():
    assert Transcriber.duration_from_pcm(16_000 * 4 * 3) == 3


def test_duration_from_pcm_rejects_malformed_size():
    with pytest.raises(TranscriptionError):
        Transcriber.duration_from_pcm(7)


def test_audio_too_long_is_a_distinct_error():
    error = AudioTooLong("too long")
    assert str(error) == "too long"
