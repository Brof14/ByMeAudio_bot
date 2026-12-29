"""Local tinyasr transcription through a persistent native worker."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


class AudioTooLong(ValueError):
    pass


class TranscriptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Transcript:
    text: str
    engine: str
    duration_seconds: float


class Transcriber:
    def __init__(
        self,
        native_binary: Path,
        model_dir: Path,
        language: str,
        beam_size: int,
        max_duration_seconds: int,
    ) -> None:
        self.native_binary = Path(native_binary)
        self.model_dir = Path(model_dir)
        self.language = language
        self.beam_size = beam_size
        self.max_duration_seconds = max_duration_seconds
        self.asr_model = self.model_dir / "en-ru-uk.tzf"
        self.vad_model = self.model_dir / "silero_vad.onnx"
        self.lid_model = self.model_dir / "tinylid.bin"
        self.para_model = self.model_dir / "tinypar.tpar"
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.RLock()

    @staticmethod
    def duration_from_pcm(byte_count: int) -> float:
        if byte_count < 0 or byte_count % 4:
            raise TranscriptionError("tinyasr returned an invalid PCM file")
        return byte_count / 4 / 16_000

    @staticmethod
    def text_from_words(words: list[dict]) -> str:
        result: list[str] = []
        for word in words:
            value = str(word.get("text", ""))
            if not value:
                continue
            if result and not word.get("join", False):
                result.append(" ")
            result.append(value)
        return "".join(result).strip()

    def _ensure_worker(self) -> subprocess.Popen[str]:
        current = self._process
        if current is not None and current.poll() is None:
            return current

        for path in (self.asr_model, self.vad_model, self.para_model):
            if not path.is_file():
                raise TranscriptionError(f"Required tinyasr model is missing: {path}")
        if self.language == "auto" and not self.lid_model.is_file():
            raise TranscriptionError(f"Language identification model is missing: {self.lid_model}")
        if not self.native_binary.is_file():
            raise TranscriptionError(f"tinyasr executable is missing: {self.native_binary}")

        command = [
            str(self.native_binary),
            str(self.asr_model),
            str(self.vad_model),
            str(self.para_model),
            str(self.lid_model) if self.language == "auto" else "-",
            self.language,
            str(self.beam_size),
        ]
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        line = process.stdout.readline()
        try:
            event = json.loads(line) if line else {}
        except json.JSONDecodeError:
            event = {}
        if event.get("event") != "ready":
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
            message = event.get("message") or "native worker did not report readiness"
            raise TranscriptionError(f"Could not start tinyasr: {message}")

        self._process = process
        logger.info(
            "tinyasr loaded: version=%s languages=%s language=%s",
            event.get("version", "?"),
            event.get("languages", "?"),
            self.language,
        )
        return process

    def warmup(self) -> None:
        try:
            with self._lock:
                self._ensure_worker()
        except Exception:
            logger.exception("Could not start tinyasr worker")

    def close(self) -> None:
        with self._lock:
            process, self._process = self._process, None
            if process is None:
                return
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)

    def _decode_to_pcm(self, source: Path, destination: Path) -> float:
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise TranscriptionError("ffmpeg and ffprobe must be installed")

        probe = subprocess.run(
            [
                ffprobe, "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(source),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if probe.returncode == 0:
            try:
                reported_duration = float(probe.stdout.strip().splitlines()[0])
            except (ValueError, IndexError):
                reported_duration = 0.0
            if reported_duration > self.max_duration_seconds:
                raise AudioTooLong(
                    f"Audio is {reported_duration:.0f}s; maximum is "
                    f"{self.max_duration_seconds}s"
                )

        result = subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-threads", "1", "-i", str(source),
                "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                "-f", "f32le", "-acodec", "pcm_f32le", str(destination),
            ],
            capture_output=True,
            text=True,
            timeout=max(120, self.max_duration_seconds * 2),
            check=False,
        )
        if result.returncode != 0:
            details = result.stderr.strip().splitlines()
            reason = details[-1] if details else "unsupported or damaged audio"
            raise TranscriptionError(f"Could not decode audio: {reason}")

        duration = self.duration_from_pcm(destination.stat().st_size)
        if duration > self.max_duration_seconds:
            raise AudioTooLong(
                f"Audio is {duration:.0f}s; maximum is {self.max_duration_seconds}s"
            )
        return duration

    def transcribe_bytes(self, data: bytes) -> Transcript:
        if not data:
            return Transcript("", "tinyasr", 0.0)

        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="bymeaudio-") as temp_dir:
            directory = Path(temp_dir)
            source = directory / "source.bin"
            pcm = directory / "audio.f32le"
            source.write_bytes(data)
            duration = self._decode_to_pcm(source, pcm)
            if duration <= 0:
                return Transcript("", "tinyasr", duration)

            words: list[dict] = []
            with self._lock:
                process = self._ensure_worker()
                if process.stdin is None or process.stdout is None:
                    raise TranscriptionError("tinyasr worker streams are unavailable")
                try:
                    process.stdin.write(f"{pcm}\n")
                    process.stdin.flush()
                except (BrokenPipeError, OSError) as exc:
                    self._process = None
                    raise TranscriptionError("tinyasr worker stopped unexpectedly") from exc

                while True:
                    line = process.stdout.readline()
                    if not line:
                        self._process = None
                        raise TranscriptionError("tinyasr worker exited during transcription")
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError as exc:
                        self._process = None
                        raise TranscriptionError("tinyasr worker returned invalid output") from exc

                    kind = event.get("event")
                    if kind == "piece":
                        chunk = event.get("words", [])
                        if isinstance(chunk, list):
                            words.extend(item for item in chunk if isinstance(item, dict))
                    elif kind == "error":
                        raise TranscriptionError(str(event.get("message", "tinyasr failed")))
                    elif kind == "done":
                        break
                    else:
                        raise TranscriptionError(f"Unexpected tinyasr event: {kind!r}")

        text = self.text_from_words(words)
        logger.info(
            "tinyasr finished: duration=%.1fs elapsed=%.1fs words=%d",
            duration,
            time.perf_counter() - started,
            len(words),
        )
        return Transcript(text, "tinyasr", duration)
