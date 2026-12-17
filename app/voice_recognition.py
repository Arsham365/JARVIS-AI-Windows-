from __future__ import annotations

import io
import threading
import wave

import sounddevice as sd
from PySide6.QtCore import QThread, Signal


SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
MAX_RECORD_SECONDS = 45


class CloudTranscriptionWorker(QThread):
    """Record a short microphone clip locally, then transcribe after the user stops."""

    recording_changed = Signal(bool)
    processing_changed = Signal(bool)
    recognized = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, api_key: str) -> None:
        super().__init__()
        self.api_key = api_key
        self._stop_event = threading.Event()
        self._cancelled = False
        self._chunks: list[bytes] = []
        self._frames = 0

    def stop_recording(self) -> None:
        """Finish recording and submit the clip for transcription."""
        self._stop_event.set()

    def cancel(self) -> None:
        """Discard the clip and do not upload it (used when closing the app)."""
        self._cancelled = True
        self._stop_event.set()

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.status.emit(f"وضعیت میکروفون: {status}")
        if self._stop_event.is_set():
            return

        remaining = (MAX_RECORD_SECONDS * SAMPLE_RATE) - self._frames
        if remaining <= 0:
            self._stop_event.set()
            return

        accepted_frames = min(frames, remaining)
        raw = bytes(indata)
        expected_bytes = accepted_frames * CHANNELS * SAMPLE_WIDTH
        self._chunks.append(raw[:expected_bytes])
        self._frames += accepted_frames

        if self._frames >= MAX_RECORD_SECONDS * SAMPLE_RATE:
            self._stop_event.set()
            self.status.emit("حداکثر ۴۵ ثانیه ضبط شد؛ در حال تبدیل گفتار…")

    def run(self) -> None:
        try:
            self.recording_changed.emit(True)
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=8000,
                dtype="int16",
                channels=CHANNELS,
                callback=self._audio_callback,
            ):
                while not self._stop_event.wait(0.1):
                    pass
        except Exception as exc:
            self.recording_changed.emit(False)
            self.failed.emit(
                "میکروفون در دسترس نیست. ورودی صدا و اجازه دسترسی میکروفون ویندوز را بررسی کن.\n"
                f"جزئیات: {type(exc).__name__}"
            )
            return

        self.recording_changed.emit(False)

        if self._cancelled:
            self._chunks.clear()
            return

        pcm = b"".join(self._chunks)
        self._chunks.clear()
        if len(pcm) < SAMPLE_RATE * SAMPLE_WIDTH // 3:
            self.failed.emit("صدای کافی ضبط نشد. دوباره شروع کن و بعد از صحبت، دکمه توقف را بزن.")
            return

        self.processing_changed.emit(True)
        self.status.emit("در حال تبدیل صدای فارسی…")
        try:
            from openai import OpenAI, APIConnectionError, AuthenticationError, RateLimitError

            audio_buffer = io.BytesIO()
            with wave.open(audio_buffer, "wb") as wav_file:
                wav_file.setnchannels(CHANNELS)
                wav_file.setsampwidth(SAMPLE_WIDTH)
                wav_file.setframerate(SAMPLE_RATE)
                wav_file.writeframes(pcm)

            client = OpenAI(api_key=self.api_key, timeout=45.0, max_retries=1)
            transcription = client.audio.transcriptions.create(
                model="gpt-transcribe",
                file=("jarvis-persian.wav", audio_buffer.getvalue(), "audio/wav"),
                prompt="گفتار روزمره فارسی ایران درباره کار با رایانه، ویندوز و دستیار صوتی. متن را دقیقاً مطابق صدای گوینده پیاده کن و چیزی به گفته او اضافه نکن.",
                extra_body={
                    "languages": ["fa"],
                    "keywords": [
                        "جارویس",
                        "JARVIS",
                        "ویندوز",
                        "نوت‌پد",
                        "ماشین حساب",
                        "فایل اکسپلورر",
                        "مرورگر",
                    ],
                },
            )
            transcript = (getattr(transcription, "text", "") or "").strip()
            if transcript:
                self.recognized.emit(transcript)
            else:
                self.failed.emit("متنی از صدا تشخیص داده نشد. نزدیک‌تر به میکروفون صحبت کن و دوباره امتحان کن.")
        except AuthenticationError:
            self.failed.emit("کلید API معتبر نیست یا دسترسی تبدیل صدا فعال نیست.")
        except RateLimitError:
            self.failed.emit("سهمیه یا اعتبار API برای تبدیل صدا کافی نیست. حساب را با سرپرست بررسی کن.")
        except APIConnectionError:
            self.failed.emit("ارتباط با سرویس تبدیل صدا برقرار نشد. اینترنت را بررسی کن.")
        except Exception as exc:
            self.failed.emit(f"تبدیل گفتار ناموفق بود ({type(exc).__name__}).")
        finally:
            self.processing_changed.emit(False)
