from __future__ import annotations

import json
import queue
import re
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path

import psutil
import sounddevice as sd
import pyttsx3
from vosk import KaldiRecognizer, Model
from ai_brain import AIWorker, AISettingsDialog, load_api_key, load_model, load_cloud_transcription_enabled
from voice_recognition import CloudTranscriptionWorker
from safe_tools import FileAccessDialog
from launcher import WindowsLauncher
from ui_theme import apply_card_glow, apply_dialog_theme, install_application_theme
from core_visual import HolographicCoreWidget
from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot, QSettings, QRectF, QPointF, QDate
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QLinearGradient, QRadialGradient, QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QCalendarWidget, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QInputDialog, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
    QTextBrowser, QGraphicsDropShadowEffect
)

APP_NAME = "JARVIS AI 0.9.3"
SAMPLE_RATE = 16000


def resource_path(relative: str) -> Path:
    """Resolve files both in development and in a PyInstaller bundle."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return root / relative


def normalize_text(text: str) -> str:
    replacements = str.maketrans({"ي": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه"})
    return " ".join(text.translate(replacements).strip().lower().split())


UI_FONT_FAMILY = "Arial"


def configure_ui_font(app: QApplication) -> tuple[str, list[str]]:
    """Select an installed Windows font instead of assuming Segoe UI is available."""
    global UI_FONT_FAMILY
    families = QFontDatabase.families()
    by_casefold = {name.casefold(): name for name in families}
    preferred = (
        "Tahoma",
        "Arial",
        "Segoe UI",
        "Verdana",
        "Microsoft Sans Serif",
        "DejaVu Sans",
        "Liberation Sans",
    )
    UI_FONT_FAMILY = next(
        (by_casefold[name.casefold()] for name in preferred if name.casefold() in by_casefold),
        families[0] if families else "Arial",
    )
    app.setFont(QFont(UI_FONT_FAMILY, 10))
    install_application_theme(app)
    return UI_FONT_FAMILY, sorted(families, key=str.casefold)


def prepare_speech_text(text: str) -> str:
    """Remove markup and links so the installed Windows voice reads cleaner prose."""
    text = re.sub(r"```.*?```", "متن کد در پنجره نمایش داده شده است.", text, flags=re.DOTALL)
    text = re.sub(r"https?://\S+", "لینک", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(^|\s)[#>*_~]+", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()[:1400]


class VoiceWorker(QThread):
    """Text-to-speech runs away from the GUI thread."""
    spoken = Signal(str)
    speaking_changed = Signal(bool)
    warning = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._messages: queue.Queue[str | None] = queue.Queue()

    def say(self, text: str) -> None:
        cleaned = prepare_speech_text(text)
        if cleaned:
            self._messages.put(cleaned)

    def stop(self) -> None:
        self._messages.put(None)
        self.wait(2500)

    def run(self) -> None:
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", 158)
            engine.setProperty("volume", 0.92)
            settings = QSettings("JARVIS-AI", "JARVIS")
            preferred_id = settings.value("speech_voice_id", "", type=str)
            voices = engine.getProperty("voices") or []
            selected_voice = next((v for v in voices if getattr(v, "id", "") == preferred_id), None)
            if selected_voice is None:
                for voice in voices:
                    metadata = " ".join([
                        str(getattr(voice, "name", "")),
                        str(getattr(voice, "id", "")),
                        " ".join(str(x) for x in getattr(voice, "languages", []) or []),
                    ]).casefold()
                    if any(tag in metadata for tag in ("persian", "farsi", "fa-ir", "fa_ir", "iranian")):
                        selected_voice = voice
                        break
            if selected_voice is not None:
                engine.setProperty("voice", selected_voice.id)
        except Exception as exc:
            self.warning.emit(f"موتور صدا در دسترس نیست: {exc}")
            return

        while True:
            message = self._messages.get()
            if message is None:
                break
            try:
                self.speaking_changed.emit(True)
                engine.say(message)
                engine.runAndWait()
                self.spoken.emit(message)
            except Exception as exc:
                self.warning.emit(f"خطا در پخش صدا: {exc}")
            finally:
                self.speaking_changed.emit(False)

        try:
            engine.stop()
        except Exception:
            pass


class SpeechWorker(QThread):
    recognized = Signal(str)
    partial = Signal(str)
    failed = Signal(str)
    listening_changed = Signal(bool)

    def __init__(self, model_path: Path) -> None:
        super().__init__()
        self.model_path = model_path
        self._stop_event = threading.Event()
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=80)

    def stop(self) -> None:
        self._stop_event.set()
        self.wait(4000)

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.failed.emit(f"وضعیت ورودی صدا: {status}")
        try:
            self._audio.put_nowait(bytes(indata))
        except queue.Full:
            try:
                self._audio.get_nowait()
                self._audio.put_nowait(bytes(indata))
            except queue.Empty:
                pass

    def run(self) -> None:
        try:
            if not self.model_path.exists():
                raise FileNotFoundError(f"مدل فارسی پیدا نشد: {self.model_path}")
            model = Model(str(self.model_path))
            recognizer = KaldiRecognizer(model, SAMPLE_RATE)
            self.listening_changed.emit(True)
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=8000,
                dtype="int16",
                channels=1,
                callback=self._audio_callback,
            ):
                while not self._stop_event.is_set():
                    try:
                        chunk = self._audio.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if recognizer.AcceptWaveform(chunk):
                        result = json.loads(recognizer.Result())
                        phrase = result.get("text", "").strip()
                        if phrase:
                            self.recognized.emit(phrase)
                    else:
                        partial = json.loads(recognizer.PartialResult()).get("partial", "").strip()
                        if partial:
                            self.partial.emit(partial)
        except Exception as exc:
            self.failed.emit(
                "میکروفون یا مدل صوتی در دسترس نیست. دسترسی میکروفون ویندوز و انتخاب ورودی صدا را بررسی کن.\n"
                f"جزئیات: {exc}"
            )
        finally:
            self.listening_changed.emit(False)


class VoiceSpectrumWidget(QWidget):
    """Minimal audio spectrum; a deliberate replacement for the oversized glowing orb."""
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(80, 24)
        self.setMaximumHeight(90)
        self.phase = 0.0
        self.active = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(38)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.update()

    def _tick(self) -> None:
        self.phase += 0.18 if self.active else 0.045
        self.update()

    def paintEvent(self, event) -> None:
        import math
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QLinearGradient

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()
        height = self.height()
        mid = height * 0.5

        margin = max(6.0, min(18.0, width * 0.08))
        painter.setPen(QPen(QColor(76, 80, 92, 75), 1))
        painter.drawLine(int(margin), int(mid), int(width - margin), int(mid))
        tick_step = max(16, int(width / 7))
        for x in range(int(margin + 4), int(width - margin), tick_step):
            painter.drawLine(x, int(mid - 3), x, int(mid + 3))

        gradient = QLinearGradient(0, 0, width, 0)
        gradient.setColorAt(0.0, QColor(224, 172, 91))
        gradient.setColorAt(0.48, QColor(174, 143, 226))
        gradient.setColorAt(1.0, QColor(113, 197, 186))

        bars = max(12, min(56, width // 5))
        usable = max(1.0, width - 2 * margin)
        gap = max(1.0, min(2.8, usable / max(1, bars * 5)))
        bar_width = max(1.3, (usable - (bars - 1) * gap) / bars)
        start_x = margin
        max_height = height * 0.72

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        for index in range(bars):
            position = index / max(1, bars - 1)
            envelope = 0.20 + 0.80 * (math.sin(math.pi * position) ** 0.55)
            slow = math.sin(self.phase + index * 0.54)
            fast = math.sin(self.phase * 1.7 + index * 0.21)
            if self.active:
                amplitude = (0.18 + 0.60 * abs(slow) + 0.22 * abs(fast)) * envelope
            else:
                amplitude = (0.05 + 0.08 * abs(slow)) * envelope
            bar_height = max(4.0, max_height * amplitude)
            x = start_x + index * (bar_width + gap)
            rect = QRectF(x, mid - bar_height / 2, bar_width, bar_height)
            painter.drawRoundedRect(rect, bar_width / 2, bar_width / 2)
        painter.end()


class CommandCenterSurface(QWidget):
    """Deep-space command-center backdrop with subtle moving light and technical grid."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        w, h = rect.width(), rect.height()
        painter.fillRect(rect, QColor("#040b16"))

        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(0.0, QColor("#07182a"))
        base.setColorAt(0.48, QColor("#061222"))
        base.setColorAt(1.0, QColor("#030916"))
        painter.fillRect(rect, base)

        for point, radius, color in (
            (QPointF(w * 0.49, h * 0.18), max(w, h) * 0.58, QColor(16, 113, 166, 48)),
            (QPointF(w * 0.94, h * 0.82), max(w, h) * 0.38, QColor(13, 82, 137, 32)),
            (QPointF(w * 0.06, h * 0.72), max(w, h) * 0.32, QColor(8, 117, 153, 26)),
        ):
            glow = QRadialGradient(point, radius)
            glow.setColorAt(0.0, color)
            glow.setColorAt(1.0, QColor(color.red(), color.green(), color.blue(), 0))
            painter.fillRect(rect, glow)

        # Fine blueprint grid.
        painter.setPen(QPen(QColor(48, 132, 170, 20), 1))
        step_x, step_y = 42, 34
        for x in range(0, w, step_x):
            painter.drawLine(x, 0, x, h)
        for y in range(0, h, step_y):
            painter.drawLine(0, y, w, y)

        # Sparse glowing intersections.
        for index in range(58):
            x = (index * 127 + 31) % max(w, 1)
            y = (index * 83 + 17) % max(h, 1)
            alpha = 18 + (index * 11) % 42
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(75, 204, 239, alpha))
            painter.drawEllipse(QPointF(float(x), float(y)), 1.0, 1.0)

        # Quiet circuit traces around the perimeter.
        painter.setPen(QPen(QColor(45, 154, 193, 26), 1.2))
        margin = 20
        for y in (int(h * 0.22), int(h * 0.78)):
            painter.drawPolyline([
                QPointF(margin, y),
                QPointF(margin + 28, y),
                QPointF(margin + 42, y - 10),
                QPointF(margin + 88, y - 10),
            ])
        painter.end()


class CoreOrbWidget(QWidget):
    """Animated holographic JARVIS core, drawn natively with Qt."""
    def __init__(self) -> None:
        super().__init__()
        self.phase = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(42)
        self.setMinimumSize(300, 190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def _tick(self) -> None:
        self.phase = (self.phase + 0.9) % 360
        self.update()

    def paintEvent(self, event) -> None:
        import math

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        radius = min(w * 0.27, h * 0.44)
        radius = max(48.0, radius)

        painter.fillRect(self.rect(), QColor("#061323"))

        # Star field and subtle technical grid.
        for i in range(68):
            x = (i * 73 + 19) % max(w, 1)
            y = (i * 41 + 13) % max(h, 1)
            alpha = 45 + int(35 * (0.5 + 0.5 * math.sin(self.phase * 0.035 + i)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(91, 196, 235, alpha))
            painter.drawEllipse(QPointF(float(x), float(y)), 1.0 if i % 3 else 1.5, 1.0 if i % 3 else 1.5)

        # Orbit ellipses.
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self.phase * 0.23)
        for width_factor, height_factor, alpha in ((2.20, 0.62, 92), (2.65, 0.38, 76), (1.95, 0.92, 48)):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(83, 201, 239, alpha), 1.0))
            painter.drawEllipse(QRectF(-radius * width_factor / 2, -radius * height_factor / 2,
                                       radius * width_factor, radius * height_factor))
        painter.restore()

        # Rotating holographic scan arcs.
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self.phase * -0.46)
        for inset, span, alpha in ((1.12, 72, 150), (1.24, 38, 105), (1.36, 24, 70)):
            arc_rect = QRectF(-radius * inset, -radius * inset, radius * inset * 2, radius * inset * 2)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(69, 224, 255, alpha), 1.3))
            painter.drawArc(arc_rect, int(self.phase * 16), span * 16)
        painter.restore()

        # Holographic ground rings.
        painter.save()
        painter.translate(cx, cy + radius * 0.83)
        painter.rotate(-8)
        for idx in range(9):
            ww = radius * (2.65 - idx * 0.18)
            hh = radius * (0.43 - idx * 0.028)
            painter.setPen(QPen(QColor(40, 197, 237, max(22, 95 - idx * 8)), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(-ww / 2, -hh / 2, ww, hh))
        painter.restore()

        # Core glow.
        glow = QRadialGradient(QPointF(cx - radius * 0.22, cy - radius * 0.28), radius * 1.4)
        glow.setColorAt(0.0, QColor(53, 161, 219, 108))
        glow.setColorAt(0.52, QColor(13, 69, 119, 68))
        glow.setColorAt(1.0, QColor(4, 20, 39, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(cx - radius * 1.5, cy - radius * 1.5, radius * 3.0, radius * 3.0))

        # Sphere body.
        body = QRadialGradient(QPointF(cx - radius * 0.34, cy - radius * 0.40), radius * 1.55)
        body.setColorAt(0.0, QColor("#183d60"))
        body.setColorAt(0.48, QColor("#0b2846"))
        body.setColorAt(1.0, QColor("#061426"))
        painter.setBrush(body)
        painter.setPen(QPen(QColor(89, 217, 250, 190), 1.4))
        painter.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))

        # Latitude and longitude wireframe.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for k in (-0.78, -0.56, -0.32, 0.0, 0.32, 0.56, 0.78):
            yy = cy + k * radius
            half = radius * math.sqrt(max(0.0, 1.0 - k * k))
            painter.setPen(QPen(QColor(79, 183, 226, 65 if k else 118), 0.8))
            painter.drawEllipse(QRectF(cx - half, yy - max(4.0, radius * 0.12 * (1 - abs(k))),
                                       half * 2, max(8.0, radius * 0.24 * (1 - abs(k)))))
        for angle in range(0, 180, 22):
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(angle + self.phase * 0.12)
            painter.setPen(QPen(QColor(73, 179, 225, 58), 0.75))
            painter.drawEllipse(QRectF(-radius * 0.34, -radius, radius * 0.68, radius * 2))
            painter.restore()

        # Network nodes on the sphere and orbit.
        for i in range(26):
            angle = math.radians(i * 137.5 + self.phase * 0.55)
            orbit = radius * (0.48 + 0.38 * ((i % 5) / 5))
            x = cx + math.cos(angle) * orbit
            y = cy + math.sin(angle) * orbit * 0.82
            pulse = 0.5 + 0.5 * math.sin(self.phase * 0.06 + i)
            node = QColor(98, 229, 255, int(75 + pulse * 140))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(node)
            painter.drawEllipse(QPointF(x, y), 1.4 + pulse * 1.6, 1.4 + pulse * 1.6)

        # Bright orbit beacons.
        for side in (-1, 1):
            bx = cx + side * radius * 1.34
            by = cy + math.sin(math.radians(self.phase * 1.1 + side * 28)) * radius * 0.10
            painter.setPen(QPen(QColor(91, 224, 255, 170), 1.0))
            painter.setBrush(QColor(105, 228, 255, 190))
            painter.drawEllipse(QPointF(bx, by), 3.1, 3.1)
            painter.setPen(QPen(QColor(80, 207, 245, 90), 1.0))
            painter.drawLine(QPointF(bx - side * 12, by), QPointF(bx + side * 12, by))

        # Core typography.
        painter.setPen(QColor("#70edff"))
        painter.setFont(QFont(UI_FONT_FAMILY, max(13, int(radius * 0.27)), QFont.Weight.Bold))
        painter.drawText(QRectF(cx - radius * 0.95, cy - 14, radius * 1.9, 32),
                         Qt.AlignmentFlag.AlignCenter, "J A R V I S")
        painter.setPen(QColor("#91eaff"))
        painter.setFont(QFont(UI_FONT_FAMILY, max(7, int(radius * 0.105)), QFont.Weight.DemiBold))
        painter.drawText(QRectF(cx - radius * 0.65, cy + 18, radius * 1.3, 20),
                         Qt.AlignmentFlag.AlignCenter, "A I   C O R E")
        painter.setPen(QColor("#7fa8c8"))
        painter.setFont(QFont(UI_FONT_FAMILY, 7))
        painter.drawText(QRectF(cx - 60, cy + 39, 120, 14),
                         Qt.AlignmentFlag.AlignCenter, "DESKTOP COMMAND CENTER")
        painter.end()


class GaugeWidget(QWidget):
    """Compact live system gauge for CPU, RAM, or disk."""
    def __init__(self, title: str, value: float = 0.0) -> None:
        super().__init__()
        self.title = title
        self.value = max(0.0, min(100.0, float(value)))
        self.setMinimumSize(70, 76)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_value(self, value: float) -> None:
        self.value = max(0.0, min(100.0, float(value)))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        side = min(w - 12, h - 15)
        side = max(36, side)
        rect = QRectF((w - side) / 2, 4, side, side)
        pen = QPen(QColor("#183b56"), 5.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(rect, 225 * 16, -270 * 16)

        active_pen = QPen(QColor("#37d7f0"), 5.5)
        active_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(active_pen)
        painter.drawArc(rect, 225 * 16, int(-270 * 16 * self.value / 100.0))

        painter.setPen(QColor("#f0f7ff"))
        painter.setFont(QFont(UI_FONT_FAMILY, max(8, int(side * 0.17)), QFont.Weight.Bold))
        painter.drawText(QRectF(0, rect.top() + side * 0.32, w, side * 0.32),
                         Qt.AlignmentFlag.AlignCenter, f"{self.value:.0f}%")
        painter.setPen(QColor("#83a8c6"))
        painter.setFont(QFont(UI_FONT_FAMILY, 8, QFont.Weight.DemiBold))
        painter.drawText(QRectF(0, rect.bottom() + 2, w, 14),
                         Qt.AlignmentFlag.AlignCenter, self.title.upper())
        painter.end()


class JARVISWindow(QMainWindow):
    def __init__(self, *, start_workers: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("JARVIS AI 0.9.3 | Holographic Command Center")
        self.setMinimumSize(1240, 700)
        self.resize(1600, 920)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.ui_message_history: list[tuple[str, str, datetime]] = []
        self.activity_events: list[tuple[str, str, str, datetime]] = []
        self.chat_dialog: QDialog | None = None
        self.chat_messages_layout: QVBoxLayout | None = None
        self._focus_mode = False
        self.speech_worker: SpeechWorker | None = None
        self.cloud_speech_worker: CloudTranscriptionWorker | None = None
        self.cloud_processing = False
        self._voice_listening = False
        self.active_cloud_mode = False
        self.ai_worker: AIWorker | None = None
        self.chat_history: list[dict[str, str]] = []
        self.launcher = WindowsLauncher(extra_search_roots=self._launcher_extra_roots)
        self.voice_worker = VoiceWorker()
        self.voice_worker.warning.connect(self._show_warning)
        self.voice_worker.speaking_changed.connect(self._set_speaking)
        if start_workers:
            self.voice_worker.start()
        self._build_ui()
        self._add_activity("SYSTEM", "Command center initialized", "READY")
        self._add_activity(
            "VOICE",
            "Persian Vosk model ready" if resource_path("models/vosk-model-small-fa-0.42").exists()
            else "Persian model not found",
            "LOCAL"
        )
        self._add_activity(
            "AI CORE",
            "OpenAI provider configured" if load_api_key() else "Local command mode",
            "READY"
        )
        self._append_message(
            "JARVIS",
            "سلام! من جارویس هستم. برای شروع، دکمه میکروفون را روشن کن یا فرمانت را تایپ کن."
        )
        self._append_message(
            "راهنما",
            "نمونه فرمان‌ها: ساعت چنده؟، نوت‌پد رو باز کن، ماشین‌حساب رو باز کن، گوگل رو باز کن، یوتیوب رو باز کن، خروج."
        )

    def _build_ui(self) -> None:
        self.action_buttons: dict[str, QPushButton] = {}
        self.header_buttons: dict[str, QPushButton] = {}
        self.quick_buttons: dict[str, QPushButton] = {}
        self.footer_buttons: dict[str, QPushButton] = {}

        def bind_action(key: str, button: QPushButton, callback) -> None:
            method_name = getattr(callback, "__name__", None)
            is_window_method = getattr(callback, "__self__", None) is self and bool(method_name)
            if is_window_method:
                button.clicked.connect(
                    lambda checked=False, name=method_name: getattr(self, name)()
                )
            else:
                button.clicked.connect(lambda checked=False, action=callback: action())
            self.action_buttons[key] = button

        self.setStyleSheet("""
            QMainWindow {
                background:#030916;
                color:#e7f4ff;
            }
            QWidget#root {
                background:transparent;
                color:#e7f4ff;
            }
            QFrame#sidebar {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #0b1c2d,stop:1 #071322);
                border:1px solid #183b52;
                border-radius:12px;
            }
            QFrame#topbar {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #102b43,stop:0.52 #0b1b2d,stop:1 #0a1626);
                border:1px solid #2a617d;
                border-radius:13px;
            }
            QFrame#dashboardPanel {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #10283d,stop:0.38 #0a1a2c,stop:1 #071322);
                border:1px solid #28617d;
                border-radius:14px;
            }
            QFrame#dashboardPanel:hover {
                border:1px solid #48b6d5;
            }
            QFrame#smallCard {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #16344d,stop:1 #0d2033);
                border:1px solid #2a5875;
                border-radius:10px;
            }
            QFrame#smallCard:hover {
                border:1px solid #3c96b7;
            }
            QFrame#voiceCard {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #10283e,stop:1 #0a192a);
                border:1px solid #255a76;
                border-radius:10px;
            }
            QFrame#footerBar {
                background:#081827;
                border:1px solid #1a4a65;
                border-radius:12px;
            }
            QLabel#brand {
                color:#e9fbff;
                font-size:23px;
                font-weight:900;
                letter-spacing:4px;
            }
            QLabel#brandSub {
                color:#55cfe6;
                font-size:8px;
                font-weight:900;
                letter-spacing:2px;
            }
            QLabel#eyebrow {
                color:#64d9ef;
                font-size:8px;
                font-weight:900;
                letter-spacing:1.35px;
            }
            QLabel#panelTitle {
                color:#b8f1ff;
                font-size:11px;
                font-weight:900;
                letter-spacing:1.25px;
            }
            QLabel#mainClock {
                color:#65e8ff;
                font-size:23px;
                font-weight:900;
                letter-spacing:1px;
            }
            QLabel#dateLabel {
                color:#a8c8df;
                font-size:8px;
                font-weight:700;
            }
            QLabel#muted {
                color:#96b6ce;
                font-size:10px;
            }
            QLabel#value {
                color:#eff8ff;
                font-size:11px;
                font-weight:800;
            }
            QLabel#statusGreen {
                color:#67f1c1;
                font-size:8px;
                font-weight:900;
            }
            QLabel#statusAmber {
                color:#ffd06f;
                font-size:8px;
                font-weight:900;
            }
            QLabel#statusBlue {
                color:#74dcf2;
                font-size:8px;
                font-weight:900;
            }
            QPushButton#navButton {
                text-align:left;
                background:transparent;
                border:1px solid transparent;
                border-radius:7px;
                color:#a9c5db;
                padding:8px 9px;
                font-size:9px;
                font-weight:700;
            }
            QPushButton#navButton:hover {
                background:#102b42;
                border:1px solid #20526d;
                color:#e3faff;
            }
            QPushButton#navActive {
                text-align:left;
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #124263,stop:1 #0c2d48);
                border:1px solid #2e9abb;
                border-radius:7px;
                color:#eaffff;
                padding:8px 9px;
                font-size:9px;
                font-weight:900;
            }
            QPushButton#quickButton {
                text-align:left;
                background:#0e263b;
                border:1px solid #27516a;
                border-radius:7px;
                color:#d5efff;
                padding:7px 8px;
                font-size:9px;
                font-weight:700;
            }
            QPushButton#quickButton:hover {
                background:#153b56;
                border-color:#4bc0dc;
            }
            QPushButton#iconButton {
                background:#0c2134;
                color:#92dcee;
                border:1px solid #244c66;
                border-radius:8px;
                padding:5px 8px;
                font-size:12px;
            }
            QPushButton#primary {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #138cae,stop:1 #245c9d);
                border:1px solid #59dff5;
                border-radius:20px;
                color:#ffffff;
                padding:8px 15px;
                font-size:9px;
                font-weight:900;
            }
            QPushButton#primary:hover {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #19a9ce,stop:1 #3476ba);
            }
            QPushButton#subtleButton {
                background:#0d2438;
                color:#a8d7e9;
                border:1px solid #234d68;
                border-radius:8px;
                padding:7px 9px;
                font-size:8px;
                font-weight:800;
            }
            QLineEdit#searchInput, QLineEdit#commandInput {
                background:#071525;
                border:1px solid #244c68;
                border-radius:8px;
                padding:7px 10px;
                color:#e9f8ff;
                font-size:9px;
            }
            QLineEdit#searchInput:focus, QLineEdit#commandInput:focus {
                border:1px solid #51cce6;
            }
            QScrollArea {
                background:transparent;
                border:none;
            }
            QScrollBar:vertical {
                background:#091827;
                width:6px;
                margin:2px;
            }
            QScrollBar::handle:vertical {
                background:#245d79;
                border-radius:3px;
                min-height:24px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
            QDialog {
                background:#071525;
                color:#eaf7ff;
            }
            QTextBrowser {
                background:#0a1a2b;
                border:1px solid #1e4861;
                border-radius:8px;
                color:#e8f5ff;
                padding:7px;
            }
        """)

        root = CommandCenterSurface()
        root.setObjectName("root")
        root.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(8)

        # LEFT NAVIGATION RAIL.
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(178)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(9, 12, 9, 10)
        side.setSpacing(7)

        brand_row = QHBoxLayout()
        logo_mark = QLabel("◉")
        logo_mark.setStyleSheet("color:#66e8fb;font-size:25px;font-weight:900;")
        brand_row.addWidget(logo_mark)
        brand_block = QVBoxLayout()
        brand_block.setSpacing(0)
        brand = QLabel("JARVIS")
        brand.setObjectName("brand")
        brand.setStyleSheet("font-size:19px;letter-spacing:3px;")
        brand_block.addWidget(brand)
        brand_sub = QLabel("COMMAND CENTER")
        brand_sub.setObjectName("brandSub")
        brand_block.addWidget(brand_sub)
        brand_row.addLayout(brand_block, 1)
        side.addLayout(brand_row)

        brand_rule = QFrame()
        brand_rule.setFixedHeight(2)
        brand_rule.setStyleSheet("background:#1d6b8a;border:none;")
        side.addWidget(brand_rule)

        nav_title = QLabel("WORKSPACE")
        nav_title.setObjectName("eyebrow")
        nav_title.setContentsMargins(4, 7, 0, 2)
        side.addWidget(nav_title)

        self.nav_buttons = {}
        menu_items = [
            ("⌂", "Command Center", "dashboard"),
            ("◈", "AI Core", "ai"),
            ("♙", "Agents", "agents"),
            ("▣", "Tasks", "tasks"),
            ("▦", "Calendar", "calendar"),
            ("▤", "Memory", "memory"),
            ("◫", "Conversations", "conversations"),
            ("⌕", "Knowledge Base", "knowledge"),
            ("⚒", "Tools & Skills", "tools"),
            ("⇄", "Workflows", "workflows"),
        ]
        for glyph, label, key in menu_items:
            button = QPushButton(f"{glyph}   {label}")
            button.setObjectName("navActive" if key == "dashboard" else "navButton")
            button.setMinimumHeight(28)
            bind_action(f"nav:{key}", button, lambda k=key: self._navigate(k))
            self.nav_buttons[key] = button
            side.addWidget(button)

        side.addStretch(1)

        voice_card = QFrame()
        voice_card.setObjectName("voiceCard")
        voice_layout = QVBoxLayout(voice_card)
        voice_layout.setContentsMargins(9, 9, 9, 9)
        voice_layout.setSpacing(5)
        voice_title = QLabel("VOICE STATUS")
        voice_title.setObjectName("eyebrow")
        voice_layout.addWidget(voice_title)

        self.waveform = VoiceSpectrumWidget()
        self.waveform.setMinimumSize(130, 48)
        self.waveform.setMaximumHeight(58)
        voice_layout.addWidget(self.waveform)

        self.mic_status_label = QLabel("Ready to listen")
        self.mic_status_label.setObjectName("muted")
        self.mic_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        voice_layout.addWidget(self.mic_status_label)

        self.side_mic_button = QPushButton("◉  Tap to Speak")
        self.side_mic_button.setObjectName("subtleButton")
        bind_action("side:voice", self.side_mic_button, self.toggle_listening)
        voice_layout.addWidget(self.side_mic_button)
        side.addWidget(voice_card)

        self.focus_mode_button = QPushButton("✧  Focus Mode")
        self.focus_mode_button.setObjectName("subtleButton")
        bind_action("side:focus", self.focus_mode_button, self._toggle_focus_mode)
        side.addWidget(self.focus_mode_button)

        self.sidebar_status = QLabel("●  READY")
        self.sidebar_status.setObjectName("statusGreen")
        self.sidebar_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.sidebar_status)

        apply_card_glow(self.sidebar, color="#287da5", blur=22, alpha=45, y_offset=2)
        root_layout.addWidget(self.sidebar)

        # MAIN COMMAND CENTER.
        content = QWidget()
        content.setObjectName("content")
        content.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(7)

        topbar = QFrame()
        topbar.setObjectName("topbar")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(12, 6, 12, 6)
        top_layout.setSpacing(7)

        self.status_label = QLabel("●  SYSTEM STATUS  •  READY")
        self.status_label.setObjectName("statusGreen")
        top_layout.addWidget(self.status_label)

        top_layout.addStretch(1)

        date_clock = QVBoxLayout()
        date_clock.setSpacing(0)
        self.date_label = QLabel(datetime.now().strftime("%A, %d %B %Y"))
        self.date_label.setObjectName("dateLabel")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        date_clock.addWidget(self.date_label)
        self.clock_label = QLabel(datetime.now().strftime("%I:%M:%S %p").lstrip("0"))
        self.clock_label.setObjectName("mainClock")
        self.clock_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        date_clock.addWidget(self.clock_label)
        top_layout.addLayout(date_clock)

        top_layout.addStretch(1)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("searchInput")
        self.search_input.setPlaceholderText("Search the web...")
        self.search_input.setFixedWidth(150)
        self.search_input.returnPressed.connect(self._run_web_search)
        top_layout.addWidget(self.search_input)

        search_button = QPushButton("⌕")
        search_button.setObjectName("iconButton")
        bind_action("header:search", search_button, self._run_web_search)
        self.header_buttons["search"] = search_button
        top_layout.addWidget(search_button)

        notification_button = QPushButton("♧")
        notification_button.setObjectName("iconButton")
        notification_button.setToolTip("Open the activity and notification center")
        bind_action("header:notifications", notification_button, self.open_activity_center)
        self.header_buttons["notifications"] = notification_button
        top_layout.addWidget(notification_button)

        settings_button = QPushButton("⚙")
        settings_button.setObjectName("iconButton")
        bind_action("header:settings", settings_button, self.open_ai_settings)
        self.header_buttons["settings"] = settings_button
        top_layout.addWidget(settings_button)

        operator_button = QPushButton("LOCAL OPERATOR  ◉")
        operator_button.setObjectName("subtleButton")
        bind_action("header:operator", operator_button, self.open_operator_center)
        self.header_buttons["operator"] = operator_button
        top_layout.addWidget(operator_button)
        apply_card_glow(topbar, color="#3bb9d5", blur=18, alpha=38, y_offset=2)
        content_layout.addWidget(topbar)

        def create_panel(title: str, tag: str = "") -> tuple[QFrame, QVBoxLayout]:
            frame = QFrame()
            frame.setObjectName("dashboardPanel")
            frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            apply_card_glow(frame, color="#2aa9d0", blur=16, alpha=34, y_offset=2)
            outer = QVBoxLayout(frame)
            outer.setContentsMargins(9, 7, 9, 8)
            outer.setSpacing(6)
            heading = QHBoxLayout()
            heading.setSpacing(5)
            label = QLabel(title.upper())
            label.setObjectName("panelTitle")
            heading.addWidget(label)
            heading.addStretch(1)
            if tag:
                badge = QLabel(tag)
                badge.setObjectName("statusGreen")
                heading.addWidget(badge)
            outer.addLayout(heading)
            rule = QFrame()
            rule.setFixedHeight(1)
            rule.setStyleSheet("background:#1c4963;border:none;")
            outer.addWidget(rule)
            body = QVBoxLayout()
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(5)
            outer.addLayout(body, 1)
            return frame, body

        # ROW ONE: core overview / animated orb / live intelligence.
        top_row = QHBoxLayout()
        top_row.setSpacing(7)

        overview_panel, overview_body = create_panel("AI Core Overview")
        overview_panel.setFixedWidth(170)
        core_items = [
            ("◉", "AI Core", "Local ready", "#45d7ed"),
            ("▤", "Memory", "Session only", "#59c8ed"),
            ("♫", "Voice", "Persian engine", "#53e4c4"),
            ("♙", "Modules", "6 available", "#ad98ff"),
            ("◇", "LLM", "OpenAI optional", "#f0bf67"),
            ("⬡", "System", "Monitoring", "#56dba9"),
        ]
        self.core_status_labels = {}
        for glyph, name, value, color in core_items:
            line = QFrame()
            line.setObjectName("smallCard")
            row = QHBoxLayout(line)
            row.setContentsMargins(6, 4, 6, 4)
            row.setSpacing(5)
            icon = QLabel(glyph)
            icon.setStyleSheet(f"color:{color};font-size:15px;font-weight:900;")
            icon.setFixedWidth(18)
            row.addWidget(icon)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            title = QLabel(name)
            title.setStyleSheet("color:#e4f3ff;font-size:10px;font-weight:800;")
            texts.addWidget(title)
            status = QLabel(value)
            status.setStyleSheet(f"color:{color};font-size:8px;")
            texts.addWidget(status)
            row.addLayout(texts, 1)
            overview_body.addWidget(line)
            self.core_status_labels[name] = status

        orb_panel, orb_body = create_panel("JARVIS AI Core", "● LIVE")
        orb_panel.setMinimumWidth(280)
        self.orb_widget = HolographicCoreWidget()
        orb_body.addWidget(self.orb_widget, 1)
        orb_glow = QGraphicsDropShadowEffect(orb_panel)
        orb_glow.setBlurRadius(42)
        orb_glow.setColor(QColor(28, 180, 236, 115))
        orb_glow.setOffset(0, 0)
        orb_panel.setGraphicsEffect(orb_glow)
        self.core_caption = QLabel("READY FOR YOUR COMMAND")
        self.core_caption.setObjectName("statusGreen")
        self.core_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        orb_body.addWidget(self.core_caption)
        orb_caption = QLabel("J A R V I S     /     PERSONAL DESKTOP INTELLIGENCE")
        orb_caption.setObjectName("eyebrow")
        orb_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        orb_body.addWidget(orb_caption)

        feed_panel, self.feed_layout = create_panel("Live Intelligence Feed", "● LIVE")
        feed_panel.setFixedWidth(226)

        top_row.addWidget(overview_panel)
        top_row.addWidget(orb_panel, 1)
        top_row.addWidget(feed_panel)
        content_layout.addLayout(top_row, 6)

        # ROW TWO: capabilities / mission timeline / quick commands.
        middle_row = QHBoxLayout()
        middle_row.setSpacing(7)

        modules_panel, modules_body = create_panel("Active Modules", "6 READY")
        module_grid = QGridLayout()
        module_grid.setContentsMargins(0, 0, 0, 0)
        module_grid.setHorizontalSpacing(5)
        module_grid.setVerticalSpacing(5)
        modules = [
            ("⌘", "Voice Engine", "Persian Vosk / cloud optional", "#42d5dc"),
            ("⌕", "AI Conversation", "OpenAI when configured", "#58c5ed"),
            ("▤", "Session Memory", "Current conversation", "#b28df2"),
            ("◉", "App Launcher", "Windows shortcuts / Steam", "#e7b85c"),
            ("▦", "File Manager", "User-selected folders", "#70b8f1"),
            ("⬡", "System Monitor", "CPU / RAM / Disk", "#4ed8aa"),
        ]
        self.module_status_labels = {}
        for index, (glyph, name, desc, color) in enumerate(modules):
            card = QFrame()
            card.setObjectName("smallCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(7, 5, 7, 5)
            row.setSpacing(6)
            icon = QLabel(glyph)
            icon.setFixedWidth(22)
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon.setStyleSheet(f"color:{color};font-size:17px;font-weight:900;")
            row.addWidget(icon)
            text_col = QVBoxLayout()
            text_col.setSpacing(1)
            title = QLabel(name)
            title.setStyleSheet("color:#e5f4ff;font-size:10px;font-weight:900;")
            text_col.addWidget(title)
            detail = QLabel(desc)
            detail.setStyleSheet("color:#83a7c2;font-size:8px;")
            detail.setWordWrap(True)
            text_col.addWidget(detail)
            row.addLayout(text_col, 1)
            module_grid.addWidget(card, index // 3, index % 3)
            self.module_status_labels[name] = detail
        modules_body.addLayout(module_grid, 1)

        timeline_panel, self.timeline_layout = create_panel("Mission Timeline", "TODAY")
        timeline_panel.setMinimumWidth(180)
        timeline_items = [
            ("NOW", "JARVIS desktop initialized", "READY"),
            ("VOICE", "Persian recognition available", "LOCAL"),
            ("AI CORE", "Provider connection status", "CHECK"),
            ("FILES", "User-controlled file access", "READY"),
        ]
        for when, label_text, state in timeline_items:
            item = QHBoxLayout()
            time_label = QLabel(when)
            time_label.setFixedWidth(43)
            time_label.setStyleSheet("color:#58cfe9;font-size:9px;font-weight:900;")
            item.addWidget(time_label)
            text_label = QLabel(label_text)
            text_label.setStyleSheet("color:#d7eafa;font-size:8px;")
            text_label.setWordWrap(True)
            item.addWidget(text_label, 1)
            state_label = QLabel(state)
            state_label.setStyleSheet("color:#66dbb7;font-size:8px;font-weight:800;")
            item.addWidget(state_label)
            timeline_panel_layout = item
            timeline_panel_layout.setSpacing(4)
            timeline_panel_item = QWidget()
            timeline_panel_item.setLayout(timeline_panel_layout)
            self.timeline_layout.addWidget(timeline_panel_item)

        quick_panel, quick_body = create_panel("Quick Commands")
        quick_panel.setFixedWidth(205)
        quick_items = [
            ("new_chat", "＋   Start New Chat", self.new_conversation),
            ("files", "▣   Open File Manager", self.open_file_manager),
            ("voice", "◉   Start Voice Chat", self.toggle_listening),
            ("web", "⌕   Search the Web", self._run_web_search),
        ]
        for key, label, callback in quick_items:
            button = QPushButton(label)
            button.setObjectName("quickButton")
            button.setMinimumHeight(30)
            bind_action(f"quick:{key}", button, callback)
            self.quick_buttons[key] = button
            quick_body.addWidget(button)
        quick_body.addStretch(1)

        middle_row.addWidget(modules_panel, 1)
        middle_row.addWidget(timeline_panel, 1)
        middle_row.addWidget(quick_panel)
        content_layout.addLayout(middle_row, 3)

        # ROW THREE: real system metrics / session memory / supported providers.
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(7)

        monitor_panel, monitor_body = create_panel("System Monitor")
        monitor_panel.setFixedWidth(250)
        gauge_row = QHBoxLayout()
        self.cpu_gauge = GaugeWidget("CPU")
        self.ram_gauge = GaugeWidget("RAM")
        self.disk_gauge = GaugeWidget("Disk")
        gauge_row.addWidget(self.cpu_gauge)
        gauge_row.addWidget(self.ram_gauge)
        gauge_row.addWidget(self.disk_gauge)
        monitor_body.addLayout(gauge_row, 1)
        monitor_hint = QLabel("LIVE DEVICE METRICS")
        monitor_hint.setObjectName("muted")
        monitor_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        monitor_body.addWidget(monitor_hint)

        memory_panel, memory_body = create_panel("Memory Insights", "SESSION")
        memory_panel.setFixedWidth(230)
        memory_line = QHBoxLayout()
        memory_text = QVBoxLayout()
        memory_text.setSpacing(3)
        self.memory_count_label = QLabel("0 messages")
        self.memory_count_label.setObjectName("value")
        memory_text.addWidget(self.memory_count_label)
        self.memory_turns_label = QLabel("0 AI context turns")
        self.memory_turns_label.setObjectName("muted")
        memory_text.addWidget(self.memory_turns_label)
        self.memory_scope_label = QLabel("Not saved to cloud")
        self.memory_scope_label.setObjectName("muted")
        memory_text.addWidget(self.memory_scope_label)
        memory_line.addLayout(memory_text, 1)
        memory_icon = QLabel("⌁\n⌁\n⌁")
        memory_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        memory_icon.setStyleSheet("color:#63dff0;font-size:23px;font-weight:800;")
        memory_line.addWidget(memory_icon)
        memory_body.addLayout(memory_line, 1)
        memory_button = QPushButton("View Conversation History  ›")
        memory_button.setObjectName("subtleButton")
        bind_action("memory:history", memory_button, self.open_memory_center)
        memory_body.addWidget(memory_button)

        llm_panel, llm_body = create_panel("LLM & Engine Status", "LOCAL + OPTIONAL CLOUD")
        llm_grid = QGridLayout()
        llm_grid.setContentsMargins(0, 0, 0, 0)
        llm_grid.setHorizontalSpacing(5)
        llm_grid.setVerticalSpacing(5)
        provider_items = [
            ("OpenAI API", "Not configured", "#9d8aff"),
            ("Vosk Persian", "Packaged local model", "#56d6c9"),
            ("Cloud Transcription", "Disabled by default", "#d9b268"),
            ("Windows TTS", "System voice", "#69b9ed"),
            ("App Launcher", "Local allowlist", "#60d6a5"),
            ("File Access", "User-selected folders", "#59c8ed"),
        ]
        self.provider_status_labels = {}
        for index, (name, value, color) in enumerate(provider_items):
            card = QFrame()
            card.setObjectName("smallCard")
            row = QVBoxLayout(card)
            row.setContentsMargins(7, 5, 7, 5)
            row.setSpacing(1)
            title = QLabel(name)
            title.setStyleSheet(f"color:{color};font-size:9px;font-weight:900;")
            row.addWidget(title)
            status = QLabel(value)
            status.setStyleSheet("color:#d5e8f7;font-size:8px;")
            row.addWidget(status)
            llm_grid.addWidget(card, index // 3, index % 3)
            self.provider_status_labels[name] = status
        llm_body.addLayout(llm_grid, 1)
        manage_providers = QPushButton("Manage AI Settings  ›")
        manage_providers.setObjectName("subtleButton")
        bind_action("providers:settings", manage_providers, self.open_ai_settings)
        llm_body.addWidget(manage_providers)

        bottom_row.addWidget(monitor_panel)
        bottom_row.addWidget(memory_panel)
        bottom_row.addWidget(llm_panel, 1)
        content_layout.addLayout(bottom_row, 3)

        # BOTTOM BAR: device state, voice control, typed command, and briefing.
        footer = QFrame()
        footer.setObjectName("footerBar")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(8, 6, 8, 6)
        footer_layout.setSpacing(6)

        self.device_chip = QLabel("▣  WINDOWS DESKTOP")
        self.device_chip.setObjectName("muted")
        footer_layout.addWidget(self.device_chip)

        self.footer_voice_status = QLabel("●  VOICE READY")
        self.footer_voice_status.setObjectName("statusGreen")
        footer_layout.addWidget(self.footer_voice_status)

        footer_layout.addStretch(1)

        self.footer_waveform = VoiceSpectrumWidget()
        self.footer_waveform.setMinimumSize(90, 28)
        self.footer_waveform.setMaximumWidth(110)
        self.footer_waveform.setMaximumHeight(32)
        footer_layout.addWidget(self.footer_waveform)

        self.input = QLineEdit()
        self.input.setObjectName("commandInput")
        self.input.setPlaceholderText("Talk to JARVIS or type a command…")
        self.input.setMinimumWidth(120)
        self.input.returnPressed.connect(self.send_typed_command)
        footer_layout.addWidget(self.input, 2)

        self.mic_button = QPushButton("TALK TO JARVIS  ◉")
        self.mic_button.setObjectName("primary")
        bind_action("footer:voice", self.mic_button, self.toggle_listening)
        self.footer_buttons["voice"] = self.mic_button
        footer_layout.addWidget(self.mic_button)

        self.stop_button = QPushButton("STOP")
        self.stop_button.setObjectName("subtleButton")
        self.stop_button.setEnabled(False)
        bind_action("footer:stop", self.stop_button, self.stop_listening)
        self.footer_buttons["stop"] = self.stop_button
        footer_layout.addWidget(self.stop_button)

        send_button = QPushButton("➤")
        send_button.setObjectName("iconButton")
        send_button.setToolTip("Send command")
        bind_action("footer:send", send_button, self.send_typed_command)
        self.footer_buttons["send"] = send_button
        footer_layout.addWidget(send_button)

        briefing_button = QPushButton("EXECUTIVE BRIEFING  ›")
        briefing_button.setObjectName("subtleButton")
        bind_action("footer:briefing", briefing_button, self._show_executive_briefing)
        self.footer_buttons["briefing"] = briefing_button
        footer_layout.addWidget(briefing_button)

        apply_card_glow(footer, color="#36c8df", blur=20, alpha=42, y_offset=2)
        content_layout.addWidget(footer)
        root_layout.addWidget(content, 1)

        self.setCentralWidget(root)

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(1000)

        self.metrics_timer = QTimer(self)
        self.metrics_timer.timeout.connect(self._update_system_metrics)
        self.metrics_timer.start(1800)

        self._refresh_ai_status()
        self._update_system_metrics()
        self._update_memory_insights()
        self._refresh_activity_panels()

    def _launcher_extra_roots(self) -> list[str]:
        """Return the last folder explicitly selected in the file manager."""
        settings = QSettings("JARVIS-AI", "JARVIS")
        last_folder = settings.value("last_file_folder", "", type=str)
        return [last_folder] if last_folder else []

    def _update_clock(self) -> None:
        now = datetime.now()
        if hasattr(self, "clock_label"):
            self.clock_label.setText(now.strftime("%I:%M:%S %p").lstrip("0"))
        if hasattr(self, "date_label"):
            self.date_label.setText(now.strftime("%A, %d %B %Y"))

    def _update_system_metrics(self) -> None:
        try:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            root = Path.home().anchor or "C:\\"
            disk = psutil.disk_usage(root).percent
        except Exception:
            cpu = ram = disk = 0.0

        if hasattr(self, "cpu_gauge"):
            self.cpu_gauge.set_value(cpu)
            self.ram_gauge.set_value(ram)
            self.disk_gauge.set_value(disk)

    def _update_memory_insights(self) -> None:
        if hasattr(self, "memory_count_label"):
            self.memory_count_label.setText(f"{len(self.ui_message_history)} messages")
        if hasattr(self, "memory_turns_label"):
            turns = sum(1 for item in self.chat_history if item.get("role") == "user")
            self.memory_turns_label.setText(f"{turns} AI context turns")
        if hasattr(self, "memory_scope_label"):
            self.memory_scope_label.setText("Current session • local")

    def _add_activity(self, category: str, description: str, status: str = "LIVE") -> None:
        self.activity_events.insert(0, (category, description, status, datetime.now()))
        self.activity_events = self.activity_events[:8]
        self._refresh_activity_panels()

    def _refresh_activity_panels(self) -> None:
        if hasattr(self, "feed_layout"):
            while self.feed_layout.count():
                item = self.feed_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            for category, description, status, stamp in self.activity_events[:5]:
                card = QFrame()
                card.setObjectName("smallCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(5, 4, 5, 4)
                row.setSpacing(5)
                marker = QLabel("◉")
                marker.setStyleSheet("color:#57d9ec;font-size:12px;")
                row.addWidget(marker)
                text_col = QVBoxLayout()
                text_col.setSpacing(1)
                title = QLabel(category)
                title.setStyleSheet("color:#62d8ef;font-size:9px;font-weight:900;")
                text_col.addWidget(title)
                desc = QLabel(description)
                desc.setWordWrap(True)
                desc.setStyleSheet("color:#d8eafa;font-size:8px;")
                text_col.addWidget(desc)
                row.addLayout(text_col, 1)
                state = QLabel(status)
                state.setStyleSheet("color:#6be0b6;font-size:9px;font-weight:900;")
                row.addWidget(state)
                self.feed_layout.addWidget(card)

        if hasattr(self, "timeline_layout"):
            while self.timeline_layout.count():
                item = self.timeline_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            for category, description, status, stamp in self.activity_events[:4]:
                row = QHBoxLayout()
                time_label = QLabel(stamp.strftime("%H:%M"))
                time_label.setFixedWidth(38)
                time_label.setStyleSheet("color:#58d4ed;font-size:9px;font-weight:900;")
                row.addWidget(time_label)
                text_label = QLabel(f"{category}: {description}")
                text_label.setWordWrap(True)
                text_label.setStyleSheet("color:#dbeafa;font-size:8px;")
                row.addWidget(text_label, 1)
                state = QLabel(status)
                state.setStyleSheet("color:#72dfb7;font-size:8px;font-weight:800;")
                row.addWidget(state)
                holder = QWidget()
                holder.setLayout(row)
                self.timeline_layout.addWidget(holder)

    def _refresh_ai_status(self) -> None:
        connected = bool(load_api_key())
        cloud_voice = load_cloud_transcription_enabled()
        model_ready = resource_path("models/vosk-model-small-fa-0.42").exists()

        if hasattr(self, "status_label"):
            self.status_label.setText("●  SYSTEM STATUS  •  READY")
        if hasattr(self, "sidebar_status"):
            self.sidebar_status.setText("●  READY")
        if hasattr(self, "ai_status_pill"):
            self.ai_status_pill.setText("OPENAI CONNECTED" if connected else "LOCAL COMMAND MODE")
        if hasattr(self, "core_ai_label"):
            self.core_ai_label.setText("Connected" if connected else "Local mode")
        if hasattr(self, "core_ai_detail"):
            self.core_ai_detail.setText(
                "Cloud AI is configured. Local Windows actions remain available."
                if connected else
                "Local command engine ready. Configure an AI provider to enable open conversation."
            )
        if hasattr(self, "voice_mode_label"):
            self.voice_mode_label.setText("Cloud transcription" if cloud_voice and connected else "Local Vosk")
        if hasattr(self, "mic_status_label"):
            self.mic_status_label.setText("Ready to listen")
        if hasattr(self, "provider_status_labels"):
            self.provider_status_labels["OpenAI API"].setText("Connected" if connected else "Not configured")
            self.provider_status_labels["Vosk Persian"].setText("Model bundled" if model_ready else "Model missing")
            self.provider_status_labels["Cloud Transcription"].setText("Enabled" if cloud_voice and connected else "Disabled")
            self.provider_status_labels["Windows TTS"].setText("System speech engine")
            self.provider_status_labels["App Launcher"].setText("Ready • allowlisted")
            self.provider_status_labels["File Access"].setText("User selected folders")
        if hasattr(self, "core_status_labels"):
            self.core_status_labels["AI Core"].setText("Connected" if connected else "Local ready")
            self.core_status_labels["Memory"].setText("Current session")
            self.core_status_labels["Voice"].setText("Cloud" if cloud_voice and connected else "Local Vosk")
            self.core_status_labels["Modules"].setText("6 available")
            self.core_status_labels["LLM"].setText("OpenAI ready" if connected else "Not configured")
            self.core_status_labels["System"].setText("Monitoring live")
        if hasattr(self, "module_status_labels"):
            self.module_status_labels["AI Conversation"].setText("OpenAI connected" if connected else "API not configured")
            self.module_status_labels["Voice Engine"].setText("Cloud mode" if cloud_voice and connected else "Local Vosk mode")
        if hasattr(self, "footer_voice_status"):
            self.footer_voice_status.setText("●  VOICE READY")
        self._update_memory_insights()

    def _open_action_hub(self, title: str, description: str, actions: list[tuple[str, str, object]]) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(640, 500)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(12)
        apply_dialog_theme(
            dialog,
            eyebrow="JARVIS MODULE CENTER",
            title=title,
            subtitle=description,
            icon="✧",
        )

        grid = QGridLayout()
        grid.setHorizontalSpacing(9)
        grid.setVerticalSpacing(9)
        for index, (label, detail, callback) in enumerate(actions):
            card = QFrame()
            card.setObjectName("jarvisDialogCard")
            apply_card_glow(card, color="#329fc2", blur=15, alpha=34, y_offset=2)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            title_label = QLabel(label)
            title_label.setStyleSheet("color:#e8f8ff;font-size:11px;font-weight:900;")
            card_layout.addWidget(title_label)
            detail_label = QLabel(detail)
            detail_label.setWordWrap(True)
            detail_label.setStyleSheet("color:#8eafc7;font-size:9px;")
            card_layout.addWidget(detail_label)
            run_button = QPushButton("OPEN  ›")
            run_button.setObjectName("primary")
            run_button.clicked.connect(
                lambda checked=False, action=callback: (
                    dialog.accept(),
                    QTimer.singleShot(0, action)
                )
            )
            card_layout.addWidget(run_button)
            grid.addWidget(card, index // 2, index % 2)
        root.addLayout(grid, 1)
        close_button = QPushButton("Close")
        close_button.setObjectName("subtleButton")
        close_button.clicked.connect(dialog.accept)
        root.addWidget(close_button)
        dialog.exec()

    def open_agents_center(self) -> None:
        self._open_action_hub(
            "JARVIS Agents",
            "این بخش میان‌بُرهای عامل‌هایی را نشان می‌دهد که واقعاً در نسخه دسکتاپ قابل اجرا هستند.",
            [
                ("Voice Agent", "شروع تشخیص گفتار فارسی و فرمان صوتی.", self.toggle_listening),
                ("Conversation Agent", "بازکردن گفت‌وگو و تاریخچه همین نشست.", self.open_conversations),
                ("App Launcher Agent", "پیداکردن برنامه‌ها و بازی‌های شناسایی‌شده ویندوز.", self.open_app_launcher),
                ("File Agent", "انتخاب پوشه، مرور فایل‌ها و پیش‌نمایش متن.", self.open_file_manager),
                ("System Agent", "نمایش وضعیت زنده CPU، RAM و حافظه ذخیره‌سازی.", self.open_system_monitor),
                ("AI Core Agent", "تنظیم ارائه‌دهنده هوش مصنوعی و موتور گفتار.", self.open_ai_settings),
            ],
        )

    def open_tools_center(self) -> None:
        self._open_action_hub(
            "Tools & Skills",
            "ابزارهای فعال همین نسخه؛ هر کارت مستقیماً ابزار مربوط را باز می‌کند.",
            [
                ("File Explorer", "مرور پوشه‌ای که خودت انتخاب می‌کنی.", self.open_file_manager),
                ("Application Launcher", "بازکردن Notepad، Calculator، برنامه‌ها و بازی‌های شناسایی‌شده.", self.open_app_launcher),
                ("Web Search", "جست‌وجو در مرورگر پیش‌فرض ویندوز.", self._run_web_search),
                ("AI Settings", "تنظیم کلید، مدل و صدای پاسخ.", self.open_ai_settings),
                ("System Monitor", "گزارش CPU، RAM، Disk و وضعیت سرویس‌ها.", self.open_system_monitor),
                ("Conversation", "بازکردن تاریخچه و ارسال پیام متنی.", self.open_conversations),
            ],
        )

    def open_workflows_center(self) -> None:
        self._open_action_hub(
            "Local Workflows",
            "گردش‌های آماده از قابلیت‌های موجود برنامه ساخته شده‌اند؛ هیچ سرویس خارجی یا تقویم آنلاین وانمود نمی‌شود.",
            [
                ("Research Session", "پرسش موضوع و بازکردن نتایج در مرورگر.", self._run_web_search),
                ("File Review", "انتخاب پوشه و بررسی فایل‌های محلی.", self.open_file_manager),
                ("Voice Session", "شروع ورودی صوتی فارسی؛ برای پایان از دکمه STOP استفاده کن.", self.toggle_listening),
                ("Daily Briefing", "گزارش وضعیت واقعی سیستم و اتصال‌ها.", self.open_system_monitor),
                ("New Work Session", "شروع گفت‌وگوی تازه و خالی‌کردن زمینه نشست قبلی.", self.new_conversation),
            ],
        )

    def open_operator_center(self) -> None:
        connected = bool(load_api_key())
        cloud_voice = load_cloud_transcription_enabled() and connected
        model_ready = resource_path("models/vosk-model-small-fa-0.42").exists()
        description = (
            f"AI provider: {'Configured' if connected else 'Local mode'}  •  "
            f"Persian model: {'Available' if model_ready else 'Missing'}  •  "
            f"Speech: {'Cloud transcription' if cloud_voice else 'Local Vosk'}"
        )
        self._open_action_hub(
            "JARVIS Operator",
            description,
            [
                ("AI Configuration", "مدیریت کلید و مدل هوش مصنوعی.", self.open_ai_settings),
                ("App Launcher", "اجرای برنامه‌ها و بازی‌های پیدا شده.", self.open_app_launcher),
                ("File Access", "مدیریت دسترسی پوشه‌ها و فایل‌ها.", self.open_file_manager),
                ("Voice Control", "فعال‌کردن میکروفون و فرمان صوتی.", self.toggle_listening),
            ],
        )

    def open_system_monitor(self) -> None:
        self._update_system_metrics()
        self._show_executive_briefing()

    def _load_local_tasks(self) -> list[dict[str, object]]:
        settings = QSettings("JARVIS-AI", "JARVIS")
        raw = settings.value("local_tasks_json", "[]", type=str)
        try:
            payload = json.loads(raw or "[]")
        except (TypeError, json.JSONDecodeError):
            payload = []
        tasks: list[dict[str, object]] = []
        if isinstance(payload, list):
            for item in payload:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title", "")).strip()
                due = str(item.get("date", ""))
                task_id = str(item.get("id", ""))
                if title and task_id:
                    tasks.append({
                        "id": task_id,
                        "title": title[:140],
                        "date": due,
                        "done": bool(item.get("done", False)),
                    })
        return tasks

    def _save_local_tasks(self, tasks: list[dict[str, object]]) -> None:
        QSettings("JARVIS-AI", "JARVIS").setValue(
            "local_tasks_json",
            json.dumps(tasks, ensure_ascii=False),
        )

    def _create_local_task(self, title: str, due_date: str | None = None) -> bool:
        cleaned = " ".join(str(title).split())[:140]
        if not cleaned:
            return False
        due = due_date or QDate.currentDate().toString(Qt.DateFormat.ISODate)
        if not QDate.fromString(due, Qt.DateFormat.ISODate).isValid():
            due = QDate.currentDate().toString(Qt.DateFormat.ISODate)
        tasks = self._load_local_tasks()
        task_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
        tasks.append({"id": task_id, "title": cleaned, "date": due, "done": False})
        self._save_local_tasks(tasks)
        self._add_activity("TASK", f"Task added: {cleaned[:48]}", "SAVED")
        return True

    def open_task_center(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("JARVIS Tasks")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(640, 520)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(11)
        apply_dialog_theme(
            dialog,
            eyebrow="PERSONAL WORKSPACE",
            title="مدیریت وظایف",
            subtitle="وظایف این بخش فقط روی همین ویندوز ذخیره می‌شوند؛ اتصال تقویم ابری فعال نیست.",
            icon="▣",
        )
        task_list = QListWidget()
        root.addWidget(task_list, 1)

        def refresh() -> None:
            tasks = self._load_local_tasks()
            task_list.blockSignals(True)
            task_list.clear()
            for task in tasks:
                state = "✓" if task["done"] else "○"
                item = QListWidgetItem(f"{state}   {task['date']}   •   {task['title']}")
                item.setData(Qt.ItemDataRole.UserRole, task["id"])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if task["done"] else Qt.CheckState.Unchecked)
                task_list.addItem(item)
            task_list.blockSignals(False)

        def on_item_changed(item: QListWidgetItem) -> None:
            task_id = item.data(Qt.ItemDataRole.UserRole)
            tasks = self._load_local_tasks()
            for task in tasks:
                if task["id"] == task_id:
                    task["done"] = item.checkState() == Qt.CheckState.Checked
                    break
            self._save_local_tasks(tasks)
            self._add_activity("TASK", "Task status updated", "UPDATED")

        def add_task() -> None:
            title, ok = QInputDialog.getText(dialog, "New task", "عنوان وظیفه:")
            if ok and title.strip() and self._create_local_task(title):
                refresh()

        def delete_selected() -> None:
            selected = task_list.currentItem()
            if selected is None:
                return
            task_id = selected.data(Qt.ItemDataRole.UserRole)
            tasks = [task for task in self._load_local_tasks() if task["id"] != task_id]
            self._save_local_tasks(tasks)
            self._add_activity("TASK", "Task deleted", "UPDATED")
            refresh()

        def clear_completed() -> None:
            tasks = [task for task in self._load_local_tasks() if not task["done"]]
            self._save_local_tasks(tasks)
            self._add_activity("TASK", "Completed tasks cleared", "UPDATED")
            refresh()

        task_list.itemChanged.connect(on_item_changed)
        refresh()
        buttons = QHBoxLayout()
        for label, callback in (
            ("＋ Add Task", add_task),
            ("Delete Selected", delete_selected),
            ("Clear Completed", clear_completed),
        ):
            button = QPushButton(label)
            button.setObjectName("primary" if label.startswith("＋") else "subtleButton")
            button.clicked.connect(lambda checked=False, action=callback: action())
            buttons.addWidget(button)
        root.addLayout(buttons)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        root.addWidget(close)
        dialog.exec()

    def open_calendar_center(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("JARVIS Local Calendar")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(680, 580)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(11)
        apply_dialog_theme(
            dialog,
            eyebrow="PERSONAL SCHEDULE",
            title="تقویم JARVIS",
            subtitle="نمایش وظایف محلی بر اساس روز انتخاب‌شده؛ داده‌ها روی همین دستگاه باقی می‌مانند.",
            icon="▦",
        )
        calendar = QCalendarWidget()
        root.addWidget(calendar)
        day_list = QListWidget()
        root.addWidget(day_list, 1)

        def refresh_day() -> None:
            selected_date = calendar.selectedDate().toString(Qt.DateFormat.ISODate)
            tasks = [task for task in self._load_local_tasks() if task["date"] == selected_date]
            day_list.clear()
            if not tasks:
                day_list.addItem("برای این روز وظیفه‌ای ثبت نشده است.")
            for task in tasks:
                mark = "✓" if task["done"] else "○"
                day_list.addItem(f"{mark}  {task['title']}")

        def add_for_day() -> None:
            selected_date = calendar.selectedDate().toString(Qt.DateFormat.ISODate)
            title, ok = QInputDialog.getText(dialog, "Add to calendar", "عنوان وظیفه یا یادآوری:")
            if ok and title.strip():
                self._create_local_task(title, selected_date)
                refresh_day()

        calendar.selectionChanged.connect(refresh_day)
        add_button = QPushButton("＋ Add to Selected Day")
        add_button.setObjectName("primary")
        add_button.clicked.connect(add_for_day)
        root.addWidget(add_button)
        refresh_day()
        dialog.exec()

    def open_activity_center(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("JARVIS Activity Center")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(700, 540)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(11)
        apply_dialog_theme(
            dialog,
            eyebrow="SYSTEM EVENT STREAM",
            title="مرکز اعلان‌ها و فعالیت‌ها",
            subtitle="رویدادهای همین نشست JARVIS؛ وضعیت‌ها از خود برنامه دریافت می‌شوند.",
            icon="◉",
        )
        activity_list = QListWidget()
        root.addWidget(activity_list, 1)

        def refresh() -> None:
            activity_list.clear()
            for category, description, status, stamp in self.activity_events:
                activity_list.addItem(
                    f"{stamp.strftime('%H:%M:%S')}   [{status}]   {category} — {description}"
                )
            if not self.activity_events:
                activity_list.addItem("No recent activity in this session.")

        def clear() -> None:
            self.activity_events.clear()
            self._refresh_activity_panels()
            refresh()

        refresh()
        row = QHBoxLayout()
        clear_button = QPushButton("Clear Activity")
        clear_button.setObjectName("subtleButton")
        clear_button.clicked.connect(clear)
        row.addWidget(clear_button)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        row.addWidget(close)
        root.addLayout(row)
        dialog.exec()

    def open_memory_center(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("JARVIS Session Memory")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(620, 480)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(11)
        apply_dialog_theme(
            dialog,
            eyebrow="CONTEXT & HISTORY",
            title="حافظه نشست JARVIS",
            subtitle="نمایش زمینه و پیام‌های همین نشست؛ این بخش حافظه دائمی یا همگام‌سازی ابری ادعا نمی‌کند.",
            icon="⌁",
        )
        turns = sum(1 for entry in self.chat_history if entry.get("role") == "user")
        summary = QLabel(
            f"Messages in this session: {len(self.ui_message_history)}\n"
            f"AI context turns: {turns}\n"
            "Storage: current session only"
        )
        summary.setStyleSheet("color:#c3e8f6;font-size:11px;")
        root.addWidget(summary)
        note = QLabel("این نسخه حافظه بلندمدت یا همگام‌سازی ابری ندارد. بستن برنامه تاریخچه نشست را پاک می‌کند.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#91b3c9;font-size:10px;")
        root.addWidget(note)
        history = QTextBrowser()
        for sender, message, stamp in self.ui_message_history[-24:]:
            history.append(f"<b>{stamp.strftime('%H:%M:%S')} · {sender}</b><br>{message.replace('<', '&lt;').replace('>', '&gt;')}")
        root.addWidget(history, 1)
        row = QHBoxLayout()
        open_button = QPushButton("Open Conversations")
        open_button.setObjectName("primary")
        open_button.clicked.connect(lambda: (dialog.accept(), QTimer.singleShot(0, self.open_conversations)))
        row.addWidget(open_button)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        row.addWidget(close)
        root.addLayout(row)
        dialog.exec()

    def open_app_launcher(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("JARVIS Application Launcher")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.resize(650, 540)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(11)
        apply_dialog_theme(
            dialog,
            eyebrow="WINDOWS APPLICATIONS",
            title="لانچر برنامه‌ها و بازی‌ها",
            subtitle="میان‌برهای ویندوز و بازی‌های قابل شناسایی در Steam و Epic در این فهرست نمایش داده می‌شوند.",
            icon="⌘",
        )
        search = QLineEdit()
        search.setPlaceholderText("جست‌وجوی برنامه یا بازی…")
        root.addWidget(search)
        app_list = QListWidget()
        root.addWidget(app_list, 1)

        names = [
            "Notepad", "Calculator", "Paint", "File Explorer",
            "Task Manager", "Control Panel",
        ]
        try:
            names.extend(
                item["name"] for item in self.launcher._installed_app_candidates()
                if item.get("name")
            )
        except Exception as exc:
            self._add_activity("APP LAUNCHER", f"Could not scan shortcuts: {type(exc).__name__}", "WARN")
        unique_names = list(dict.fromkeys(names))

        def refresh() -> None:
            query = search.text().casefold().strip()
            app_list.clear()
            for name in unique_names:
                if query and query not in name.casefold():
                    continue
                item = QListWidgetItem(name)
                item.setData(Qt.ItemDataRole.UserRole, name)
                app_list.addItem(item)

        def launch_selected() -> None:
            selected = app_list.currentItem()
            if selected is None:
                return
            name = str(selected.data(Qt.ItemDataRole.UserRole))
            handled, response = self.launcher.handle_request(f"open {name}")
            if not handled:
                response = f"درخواست اجرای «{name}» به لانچر ویندوز تحویل داده نشد."
            self._append_message("JARVIS", response)
            self.voice_worker.say(response)
            self._add_activity("APP LAUNCHER", name, "REQUESTED")
            dialog.accept()

        search.textChanged.connect(refresh)
        app_list.itemDoubleClicked.connect(lambda item: launch_selected())
        refresh()
        row = QHBoxLayout()
        open_button = QPushButton("OPEN SELECTED")
        open_button.setObjectName("primary")
        open_button.clicked.connect(launch_selected)
        row.addWidget(open_button)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        row.addWidget(close)
        root.addLayout(row)
        dialog.exec()

    def _navigate(self, key: str) -> None:
        self.current_nav_key = key
        for name, button in self.nav_buttons.items():
            button.setObjectName("navActive" if name == key else "navButton")
            button.style().unpolish(button)
            button.style().polish(button)

        actions = {
            "dashboard": lambda: self._add_activity("NAVIGATION", "Command Center selected", "READY"),
            "ai": self.open_ai_settings,
            "agents": self.open_agents_center,
            "tasks": self.open_task_center,
            "calendar": self.open_calendar_center,
            "memory": self.open_memory_center,
            "conversations": self.open_conversations,
            "knowledge": self.open_file_manager,
            "tools": self.open_tools_center,
            "workflows": self.open_workflows_center,
        }
        action = actions.get(key)
        if action is None:
            self._add_activity("NAVIGATION", f"Unknown section: {key}", "WARN")
            return
        action()

    def _toggle_focus_mode(self) -> None:
        self._focus_mode = not self._focus_mode
        self.focus_mode_button.setText("✧  Exit Focus Mode" if self._focus_mode else "✧  Focus Mode")
        if self._focus_mode:
            self.showFullScreen()
        else:
            self.showNormal()

    def _show_info_dialog(self, title: str, message: str) -> None:
        QMessageBox.information(self, title, message)

    def _run_web_search(self) -> None:
        query = self.search_input.text().strip()
        if not query:
            query, accepted = QInputDialog.getText(
                self,
                "JARVIS Web Search",
                "What should I search for?",
            )
            if not accepted or not query.strip():
                self.search_input.setFocus()
                return
            query = query.strip()
            self.search_input.setText(query)

        url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
        try:
            opened = webbrowser.open(url, new=2)
        except Exception:
            opened = False
        if opened:
            self._add_activity("WEB SEARCH", query[:64], "OPENED")
            self.status_label.setText("●  WEB SEARCH OPENED")
        else:
            self._add_activity("WEB SEARCH", query[:64], "BROWSER ERROR")
            self._show_warning("مرورگر پیش‌فرض ویندوز باز نشد. تنظیمات مرورگر را بررسی کن.")

    def _show_executive_briefing(self) -> None:
        try:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            disk = psutil.disk_usage(Path.home().anchor or "C:\\").percent
        except Exception:
            cpu = ram = disk = 0.0
        connected = bool(load_api_key())
        voice = "Cloud transcription" if load_cloud_transcription_enabled() and connected else "Local Persian Vosk"
        summary = (
            "JARVIS DESKTOP BRIEFING\n\n"
            f"System: Ready\nCPU usage: {cpu:.0f}%\nRAM usage: {ram:.0f}%\nDisk usage: {disk:.0f}%\n"
            f"AI provider: {'OpenAI configured' if connected else 'Local command mode'}\n"
            f"Speech engine: {voice}\n"
            f"Conversation messages: {len(self.ui_message_history)}\n\n"
            "This briefing uses live device metrics and current application settings."
        )
        self._show_info_dialog("Executive Briefing", summary)
        self._add_activity("BRIEFING", "Local device status summary generated", "DONE")

    def new_conversation(self) -> None:
        self.chat_history.clear()
        self.ui_message_history.clear()
        if self.chat_messages_layout is not None:
            while self.chat_messages_layout.count():
                item = self.chat_messages_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
        self._append_message(
            "JARVIS",
            "گفت‌وگوی تازه شروع شد. چطور می‌توانم کمکت کنم؟"
        )
        self.status_label.setText("●  SYSTEM STATUS  •  READY")
        self.sidebar_status.setText("●  READY")
        self._add_activity("CHAT", "New conversation started", "READY")

    def _append_message(self, sender: str, message: str) -> None:
        self.ui_message_history.append((sender, message, datetime.now()))
        self.ui_message_history = self.ui_message_history[-80:]
        self._update_memory_insights()

        if self.chat_dialog is not None and self.chat_dialog.isVisible():
            self._add_chat_dialog_bubble(sender, message)

        if sender in ("تو", "JARVIS"):
            short = message.replace("\n", " ")[:58]
            self._add_activity("CHAT", f"{sender}: {short}", "LIVE")

    def _add_chat_dialog_bubble(self, sender: str, message: str) -> None:
        if self.chat_messages_layout is None:
            return

        bubble = QFrame()
        bubble.setStyleSheet(
            "QFrame{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #173a53,stop:1 #0c2135);border:1px solid #36748f;border-radius:12px;}"
        )
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(13, 10, 13, 10)
        layout.setSpacing(5)
        label = QLabel(sender.upper())
        label.setStyleSheet("color:#75e8f7;font-size:9px;font-weight:900;letter-spacing:1px;")
        layout.addWidget(label)
        text = QLabel(message)
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.PlainText)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.setStyleSheet("color:#edf8ff;font-size:11px;")
        layout.addWidget(text)
        self.chat_messages_layout.addWidget(bubble)
        if hasattr(self, "chat_scroll"):
            QTimer.singleShot(
                20,
                lambda: self.chat_scroll.verticalScrollBar().setValue(
                    self.chat_scroll.verticalScrollBar().maximum()
                )
            )

    def open_conversations(self) -> None:
        if self.chat_dialog is None:
            dialog = QDialog(self)
            dialog.setWindowTitle("JARVIS Conversations")
            dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            dialog.resize(720, 560)
            root = QVBoxLayout(dialog)
            root.setContentsMargins(18, 18, 18, 16)
            root.setSpacing(11)
            apply_dialog_theme(
                dialog,
                eyebrow="JARVIS LIVE INTERFACE",
                title="گفت‌وگو با JARVIS",
                subtitle="تاریخچه این نشست و ارسال فرمان متنی یا پرسش جدید.",
                icon="◈",
            )

            self.chat_scroll = QScrollArea()
            self.chat_scroll.setWidgetResizable(True)
            surface = QWidget()
            self.chat_messages_layout = QVBoxLayout(surface)
            self.chat_messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            self.chat_messages_layout.setSpacing(7)
            self.chat_scroll.setWidget(surface)
            root.addWidget(self.chat_scroll, 1)

            composer = QHBoxLayout()
            self.chat_dialog_input = QLineEdit()
            self.chat_dialog_input.setPlaceholderText("پیامت را برای JARVIS بنویس…")
            self.chat_dialog_input.returnPressed.connect(self._send_from_chat_dialog)
            composer.addWidget(self.chat_dialog_input, 1)
            send = QPushButton("ارسال")
            send.setObjectName("primary")
            send.clicked.connect(lambda checked=False: self._send_from_chat_dialog())
            self.action_buttons["chat:send"] = send
            composer.addWidget(send)
            root.addLayout(composer)
            self.chat_dialog = dialog

        while self.chat_messages_layout.count():
            item = self.chat_messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for sender, message, _stamp in self.ui_message_history:
            self._add_chat_dialog_bubble(sender, message)

        self.chat_dialog.show()
        self.chat_dialog.raise_()
        self.chat_dialog.activateWindow()

    def _send_from_chat_dialog(self) -> None:
        if self.chat_dialog is None:
            return
        text = self.chat_dialog_input.text().strip()
        self.chat_dialog_input.clear()
        if text:
            self._process_user_text(text)

    def _show_warning(self, message: str) -> None:
        self._append_message("سیستم", message)
        if hasattr(self, "status_label"):
            self.status_label.setText("●  SYSTEM NOTICE")
            self.sidebar_status.setText("●  CHECK NOTICE")
        self._add_activity("SYSTEM NOTICE", message[:64], "WARN")

    @Slot(bool)
    def _set_speaking(self, active: bool) -> None:
        if active:
            self.orb_widget.set_state("speaking")
            return
        if self.cloud_processing:
            next_state = "thinking"
        elif self._voice_listening:
            next_state = "listening"
        elif self.ai_worker and self.ai_worker.isRunning():
            next_state = "thinking"
        else:
            next_state = "ready"
        self.orb_widget.set_state(next_state)

    def _set_listening(self, active: bool) -> None:
        self._voice_listening = active
        if active:
            self.orb_widget.set_state("listening")
        elif self.cloud_processing:
            self.orb_widget.set_state("thinking")
        else:
            self._set_speaking(False)
        self.waveform.set_active(active)
        if hasattr(self, "footer_waveform"):
            self.footer_waveform.set_active(active)
        self.mic_button.setEnabled(not active and not self.cloud_processing)
        self.side_mic_button.setEnabled(not active and not self.cloud_processing)
        if hasattr(self, "footer_voice_status"):
            self.footer_voice_status.setText("●  LISTENING" if active else "●  VOICE READY")
        self.stop_button.setEnabled(active)
        if active:
            self.status_label.setText("●  SYSTEM STATUS  •  LISTENING")
            self.sidebar_status.setText("●  MICROPHONE ACTIVE")
            self.mic_status_label.setText("Listening…")
            self.footer_voice_status.setText("●  LISTENING")
            self.mic_button.setText("LISTENING…")
            self.core_caption.setText("Listening for your command")
            self._add_activity("VOICE", "Microphone listening started", "LIVE")
        elif not self.cloud_processing:
            self.status_label.setText("●  SYSTEM STATUS  •  READY")
            self.sidebar_status.setText("●  READY")
            self.mic_status_label.setText("Ready to listen")
            self.footer_voice_status.setText("●  VOICE READY")
            self.core_caption.setText("Ready for your command")
            self.mic_button.setText("TALK TO JARVIS  ◉")

    def _set_cloud_processing(self, active: bool) -> None:
        self.orb_widget.set_state("thinking" if active else "ready")
        self.cloud_processing = active
        listening_now = bool(self.cloud_speech_worker and self.cloud_speech_worker.isRunning())
        self.mic_button.setEnabled(not active and not listening_now)
        self.side_mic_button.setEnabled(not active and not listening_now)
        self.stop_button.setEnabled(False)
        if active:
            self.status_label.setText("●  SYSTEM STATUS  •  TRANSCRIBING")
            self.sidebar_status.setText("●  TRANSCRIBING")
            self.mic_status_label.setText("Transcribing…")
            self.footer_voice_status.setText("●  TRANSCRIBING")
            self.core_caption.setText("Converting Persian speech…")
        else:
            self.status_label.setText("●  SYSTEM STATUS  •  READY")
            self.sidebar_status.setText("●  READY")
            self.mic_status_label.setText("Ready to listen")
            self.footer_voice_status.setText("●  VOICE READY")
            self.core_caption.setText("Ready for your command")
            self.mic_button.setText("TALK TO JARVIS  ◉")

    @Slot(str)
    def _set_voice_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.core_caption.setText(message)
        self._add_activity("VOICE", message, "INFO")

    @Slot()
    def _on_cloud_worker_finished(self) -> None:
        self.orb_widget.set_state("ready")
        self.cloud_processing = False
        self.cloud_speech_worker = None
        self.mic_button.setEnabled(True)
        self.side_mic_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status_label.setText("●  SYSTEM STATUS  •  READY")
        self.sidebar_status.setText("●  READY")
        self.mic_status_label.setText("Ready to listen")
        self.footer_voice_status.setText("●  VOICE READY")
        self.core_caption.setText("Ready for your command")
        self.mic_button.setText("TALK TO JARVIS  ◉")
        self.footer_waveform.set_active(False)

    @Slot()
    def toggle_listening(self) -> None:
        if self.cloud_speech_worker and self.cloud_speech_worker.isRunning():
            return
        if self.speech_worker and self.speech_worker.isRunning():
            return

        if load_cloud_transcription_enabled():
            api_key = load_api_key()
            if not api_key:
                QMessageBox.warning(
                    self,
                    "کلید API لازم است",
                    "حالت تشخیص ابری روشن است اما کلید API ذخیره نشده است. تنظیمات را با کمک سرپرست بررسی کن."
                )
                return
            self.active_cloud_mode = True
            self.cloud_speech_worker = CloudTranscriptionWorker(api_key)
            self.cloud_speech_worker.recording_changed.connect(self._set_listening)
            self.cloud_speech_worker.processing_changed.connect(self._set_cloud_processing)
            self.cloud_speech_worker.recognized.connect(self._handle_recognized)
            self.cloud_speech_worker.failed.connect(self._show_warning)
            self.cloud_speech_worker.status.connect(self._set_voice_status)
            self.cloud_speech_worker.finished.connect(self._on_cloud_worker_finished)
            self.cloud_speech_worker.start()
            return

        self.active_cloud_mode = False
        model_path = resource_path("models/vosk-model-small-fa-0.42")
        if not model_path.exists():
            QMessageBox.warning(
                self,
                "مدل فارسی نصب نیست",
                "مدل تشخیص گفتار فارسی در این بسته پیدا نشد. نسخه نصب‌کننده باید همراه مدل ارائه شود.\n\n"
                f"مسیر بررسی‌شده: {model_path}"
            )
            return
        self.speech_worker = SpeechWorker(model_path)
        self.speech_worker.recognized.connect(self._handle_recognized)
        self.speech_worker.partial.connect(self._show_partial)
        self.speech_worker.failed.connect(self._show_warning)
        self.speech_worker.listening_changed.connect(self._set_listening)
        self.speech_worker.start()

    @Slot()
    def stop_listening(self) -> None:
        if self.cloud_speech_worker and self.cloud_speech_worker.isRunning():
            self.cloud_speech_worker.stop_recording()
            self.stop_button.setEnabled(False)
            self.status_label.setText("●  در حال تبدیل گفتار")
            self.core_caption.setText("ضبط پایان یافت؛ در حال تبدیل امن صوت…")
            return
        if self.speech_worker and self.speech_worker.isRunning():
            self.speech_worker.stop()
        self._set_listening(False)

    @Slot(str)
    def _show_partial(self, text: str) -> None:
        self.status_label.setText(f"●  LISTENING  •  {text[:38]}")
        self.core_caption.setText(f"Recognizing: {text[:34]}")
        self.footer_voice_status.setText("●  SPEECH DETECTED")

    def open_file_manager(self) -> None:
        dialog = FileAccessDialog(self)
        dialog.exec()

    def open_ai_settings(self) -> None:
        dialog = AISettingsDialog(self)
        if dialog.exec():
            self._refresh_ai_status()
            if load_api_key():
                self.status_label.setText("●  هوش مصنوعی متصل شد")
                self._append_message("سیستم", "تنظیمات هوش مصنوعی ذخیره شد. حالا می‌توانی سؤال آزاد بپرسی.")
            else:
                self.status_label.setText("●  حالت فرمان‌های محلی")

    def _process_user_text(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if self.ai_worker and self.ai_worker.isRunning():
            self._append_message("JARVIS", "یک درخواست دیگر هنوز در حال پردازش است؛ کمی صبر کن.")
            return

        self._append_message("تو", text)
        self._add_activity("COMMAND", text[:64], "RECEIVED")
        local_response = self.handle_command(text)
        if local_response is not None:
            self._append_message("JARVIS", local_response)
            self.voice_worker.say(local_response)
            return

        api_key = load_api_key()
        if not api_key:
            message = "این سؤال نیاز به مغز هوش مصنوعی دارد. ابتدا تنظیمات هوش مصنوعی را باز کن و کلید API تأییدشده را وارد کن."
            self._append_message("JARVIS", message)
            self.voice_worker.say(message)
            return

        self.chat_history.append({"role": "user", "content": text})
        self.chat_history = self.chat_history[-12:]
        self.orb_widget.set_state("thinking")
        self.status_label.setText("●  SYSTEM STATUS  •  THINKING")
        self.sidebar_status.setText("●  PROCESSING")
        self.core_caption.setText("Processing your request…")
        self._add_activity("AI CORE", "A request was sent to the configured AI provider", "BUSY")
        self.ai_worker = AIWorker(api_key, load_model(), list(self.chat_history))
        self.ai_worker.completed.connect(self._on_ai_completed)
        self.ai_worker.failed.connect(self._on_ai_failed)
        self.ai_worker.finished.connect(self._on_ai_finished)
        self.ai_worker.start()

    @Slot(str)
    def _handle_recognized(self, text: str) -> None:
        self._process_user_text(text)

    @Slot()
    def send_typed_command(self) -> None:
        text = self.input.text().strip()
        self.input.clear()
        self._process_user_text(text)

    @Slot(str)
    def _on_ai_completed(self, answer: str) -> None:
        self.orb_widget.set_state("speaking")
        self.chat_history.append({"role": "assistant", "content": answer})
        self.chat_history = self.chat_history[-12:]
        self._append_message("JARVIS", answer)
        self.voice_worker.say(answer)
        self.status_label.setText("●  SYSTEM STATUS  •  READY")
        self.sidebar_status.setText("●  READY")
        self.core_caption.setText("Response received")
        self._add_activity("AI CORE", "AI response received", "DONE")

    @Slot(str)
    def _on_ai_failed(self, error: str) -> None:
        self.orb_widget.set_state("ready")
        self._append_message("JARVIS", error)
        self.voice_worker.say(error)
        self.status_label.setText("●  AI CONNECTION ISSUE")
        self.sidebar_status.setText("●  CHECK CONNECTION")
        self.core_caption.setText("AI connection needs attention")
        self._add_activity("AI CORE", "The AI provider returned an error", "WARN")

    @Slot()
    def _on_ai_finished(self) -> None:
        self.ai_worker = None

    def handle_command(self, raw_text: str) -> str | None:
        text = normalize_text(raw_text)

        if any(k in text for k in ("خروج", "پایان برنامه", "بستن جارویس")):
            QTimer.singleShot(900, self.close)
            return "درخواست بستن برنامه دریافت شد. خدانگهدار."

        if "ساعت" in text:
            return f"الان ساعت {datetime.now().strftime('%H:%M')} است."
        if "تاریخ" in text or "امروز چندمه" in text:
            return f"امروز {datetime.now().strftime('%Y/%m/%d')} است."

        if any(term in text for term in ("مدیریت فایل", "فایل منیجر", "مدیریت پوشه", "مدیریت فایل‌ها")):
            QTimer.singleShot(0, self.open_file_manager)
            return "پنجره مدیریت فایل‌ها را باز می‌کنم. یک پوشه انتخاب کن تا بتوانم فایل‌های همان پوشه را پیدا کنم."

        if text.startswith("جستجو ") or text.startswith("جست‌وجو ") or text.startswith("search "):
            query = text.split(" ", 1)[1] if " " in text else ""
            if query:
                webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))
                return f"نتایج جست‌وجوی «{query}» را باز کردم."

        handled, response = self.launcher.handle_request(raw_text)
        if handled:
            return response

        return None

    def closeEvent(self, event) -> None:
        if self.ai_worker and self.ai_worker.isRunning():
            self.status_label.setText("● در حال پایان دادن به درخواست…")
            self.ai_worker.wait(40000)
        if self.cloud_speech_worker and self.cloud_speech_worker.isRunning():
            self.cloud_speech_worker.cancel()
            self.cloud_speech_worker.wait(50000)
        if self.speech_worker and self.speech_worker.isRunning():
            self.speech_worker.stop()
        if self.voice_worker.isRunning():
            self.voice_worker.stop()
        event.accept()


def run_startup_smoke_test() -> int:
    """Create the real Qt window, verify it is visible, optionally save a preview, then close."""
    args = sys.argv[1:]
    screenshot_path: Path | None = None
    if "--screenshot-path" in args:
        index = args.index("--screenshot-path")
        if index + 1 >= len(args):
            raise ValueError("--screenshot-path requires a destination.")
        screenshot_path = Path(args[index + 1]).resolve()

    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    configure_ui_font(app)
    window = JARVISWindow()
    window.show()
    app.processEvents()

    if not window.isVisible():
        raise RuntimeError("JARVIS main window did not become visible.")

    if screenshot_path is not None:
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        if not window.grab().save(str(screenshot_path), "PNG"):
            raise RuntimeError(f"Unable to save dashboard preview to {screenshot_path}")
        diagnostic_path = screenshot_path.with_name("JARVIS_UI_FontDiagnostics.txt")
        diagnostic_path.write_text(
            "Selected UI font: " + UI_FONT_FAMILY + "\n"
            + "Available Qt font families:\n"
            + "\n".join(QFontDatabase.families()),
            encoding="utf-8"
        )

    window.close()
    app.processEvents()
    if window.isVisible():
        raise RuntimeError("JARVIS main window did not close cleanly.")
    return 0


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    configure_ui_font(app)
    window = JARVISWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    if "--self-test" in sys.argv[1:]:
        raise SystemExit(run_startup_smoke_test())
    raise SystemExit(main())
