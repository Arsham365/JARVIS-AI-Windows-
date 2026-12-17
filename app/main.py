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

import sounddevice as sd
import pyttsx3
from vosk import KaldiRecognizer, Model
from ai_brain import AIWorker, AISettingsDialog, load_api_key, load_model, load_cloud_transcription_enabled
from voice_recognition import CloudTranscriptionWorker
from safe_tools import FileAccessDialog
from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot, QSettings
from PySide6.QtGui import QColor, QFont, QPainter, QRadialGradient, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QVBoxLayout, QWidget, QScrollArea, QSizePolicy
)

APP_NAME = "JARVIS AI 0.7.1"
SAMPLE_RATE = 16000


def resource_path(relative: str) -> Path:
    """Resolve files both in development and in a PyInstaller bundle."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return root / relative


def normalize_text(text: str) -> str:
    replacements = str.maketrans({"ي": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه"})
    return " ".join(text.translate(replacements).strip().lower().split())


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
                engine.say(message)
                engine.runAndWait()
                self.spoken.emit(message)
            except Exception as exc:
                self.warning.emit(f"خطا در پخش صدا: {exc}")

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


class OrbWidget(QWidget):
    """Compact animated JARVIS reactor with rings, orbit particles and voice bars."""
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(190, 220)
        self.setMaximumSize(280, 300)
        self.phase = 0.0
        self.active = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(32)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.update()

    def _tick(self) -> None:
        self.phase += 0.065 if self.active else 0.022
        self.update()

    def paintEvent(self, event) -> None:
        import math
        from PySide6.QtCore import QRectF

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h * 0.43
        radius = min(w * 0.28, h * 0.24)

        # Soft atmospheric glow.
        glow = QRadialGradient(cx, cy, radius * 2.8)
        glow.setColorAt(0.0, QColor(22, 185, 225, 58 if self.active else 28))
        glow.setColorAt(0.55, QColor(11, 94, 146, 22))
        glow.setColorAt(1.0, QColor(4, 12, 24, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QRectF(cx - radius * 2.8, cy - radius * 2.8, radius * 5.6, radius * 5.6))

        # Thin technical rings.
        for index, scale in enumerate((1.28, 1.62, 1.98)):
            alpha = (130, 88, 52)[index] if self.active else (80, 52, 30)[index]
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(48, 203, 234, alpha), 1.25 if index == 0 else 0.9))
            painter.drawEllipse(QRectF(cx - radius * scale, cy - radius * scale,
                                       radius * scale * 2, radius * scale * 2))

        # Sweeping orbit arcs made of small luminous segments.
        for index in range(52):
            angle = (index / 52.0) * math.tau + self.phase * (0.55 if self.active else 0.18)
            inner = radius * 1.79
            outer = inner + (7 if index % 4 == 0 else 3)
            x1 = cx + math.cos(angle) * inner
            y1 = cy + math.sin(angle) * inner
            x2 = cx + math.cos(angle) * outer
            y2 = cy + math.sin(angle) * outer
            alpha = 210 if index % 4 == 0 else (95 if self.active else 55)
            painter.setPen(QPen(QColor(104, 232, 247, alpha), 1.15))
            painter.drawLine(int(x1), int(y1), int(x2), int(y2))

        # Main reactor: darker and more detailed, never a giant flat blue disc.
        pulse = 1.0 + 0.025 * math.sin(self.phase * 1.6)
        r = radius * pulse
        core = QRadialGradient(cx - r * 0.26, cy - r * 0.32, r * 1.55)
        core.setColorAt(0.0, QColor(135, 250, 255, 245))
        core.setColorAt(0.16, QColor(42, 190, 220, 245))
        core.setColorAt(0.52, QColor(9, 72, 110, 255))
        core.setColorAt(1.0, QColor(3, 18, 38, 255))
        painter.setPen(QPen(QColor(89, 226, 245, 220), 1.35))
        painter.setBrush(QBrush(core))
        painter.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # Inner rings and central J insignia.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(173, 246, 255, 100), 1))
        painter.drawEllipse(QRectF(cx - r * 0.72, cy - r * 0.72, r * 1.44, r * 1.44))
        painter.setPen(QPen(QColor(228, 253, 255, 245), 1))
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPointSize(25)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(cx - r, cy - r, r * 2, r * 2), Qt.AlignmentFlag.AlignCenter, "J")

        # Audio spectrum under the reactor.
        base_y = min(h - 18, cy + radius * 2.22)
        bars = 36
        gap = 2.5
        width = min(w * 0.78, 230)
        bar_w = (width - (bars - 1) * gap) / bars
        start = cx - width / 2
        for index in range(bars):
            envelope = 0.25 + 0.75 * (1 - abs((index - (bars - 1) / 2) / ((bars - 1) / 2)))
            wave = abs(math.sin(self.phase * (2.1 if self.active else 0.52) + index * 0.43))
            height = (5 + 22 * wave) * envelope if self.active else (2.5 + 4 * wave) * envelope
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(67, 220, 242, 205 if self.active else 92))
            painter.drawRoundedRect(int(start + index * (bar_w + gap)),
                                    int(base_y - height / 2), max(2, int(bar_w)),
                                    max(2, int(height)), 2, 2)

        painter.end()


class JARVISWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("JARVIS AI 0.7.1 | Desktop Assistant")
        self.setMinimumSize(1180, 760)
        self.resize(1460, 900)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.speech_worker: SpeechWorker | None = None
        self.cloud_speech_worker: CloudTranscriptionWorker | None = None
        self.cloud_processing = False
        self.active_cloud_mode = False
        self.ai_worker: AIWorker | None = None
        self.chat_history: list[dict[str, str]] = []
        self.voice_worker = VoiceWorker()
        self.voice_worker.warning.connect(self._show_warning)
        self.voice_worker.start()
        self._build_ui()
        self._append_message(
            "JARVIS",
            "سلام! من جارویس هستم. برای شروع، دکمه میکروفون را روشن کن یا فرمانت را تایپ کن."
        )
        self._append_message(
            "راهنما",
            "نمونه فرمان‌ها: ساعت چنده؟، نوت‌پد رو باز کن، ماشین‌حساب رو باز کن، گوگل رو باز کن، یوتیوب رو باز کن، خروج."
        )

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QMainWindow, QWidget#root {
                background: #070b12; color: #e8f4fc;
            }
            QFrame#sidebar {
                background: #0a121d; border: 1px solid #1b2a3a;
                border-radius: 22px;
            }
            QFrame#topbar {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #111f2e, stop:1 #0b1725);
                border: 1px solid #20384d; border-radius: 20px;
            }
            QFrame#panel {
                background: #0b1420; border: 1px solid #1b3043;
                border-radius: 20px;
            }
            QFrame#softCard {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #111f2c, stop:1 #0c1824);
                border: 1px solid #21394c; border-radius: 15px;
            }
            QFrame#composer {
                background: #0b1521; border: 1px solid #29465b;
                border-radius: 18px;
            }
            QLabel#brand {
                color: #e8fbff; font-size: 23px; font-weight: 900;
                letter-spacing: 3px;
            }
            QLabel#eyebrow {
                color: #57d8eb; font-size: 9px; font-weight: 800;
                letter-spacing: 2px;
            }
            QLabel#heroTitle {
                color: #f0f8ff; font-size: 25px; font-weight: 800;
            }
            QLabel#sectionTitle {
                color: #e9f6fc; font-size: 16px; font-weight: 800;
            }
            QLabel#muted { color: #7e9aae; font-size: 11px; }
            QLabel#status {
                color: #7de8ee; font-size: 11px; font-weight: 800;
                padding: 7px 10px; background: #0c2933;
                border: 1px solid #1b5564; border-radius: 10px;
            }
            QLabel#metricLabel {
                color: #6f8da3; font-size: 8px; font-weight: 800;
                letter-spacing: 1.5px;
            }
            QLabel#metricValue {
                color: #e6f5fb; font-size: 14px; font-weight: 800;
            }
            QLabel#bubbleSender {
                color: #6dd9ea; font-size: 9px; font-weight: 900;
                letter-spacing: 1.4px;
            }
            QLabel#bubbleText {
                color: #eaf3f8; font-size: 12px;
            }
            QFrame#assistantBubble {
                background: #112234; border: 1px solid #294b63;
                border-left: 3px solid #32b9d1; border-radius: 15px;
            }
            QFrame#userBubble {
                background: #123849; border: 1px solid #24718a;
                border-right: 3px solid #50d3e6; border-radius: 15px;
            }
            QFrame#systemBubble {
                background: #141d29; border: 1px solid #314052;
                border-radius: 12px;
            }
            QLineEdit#commandInput {
                background: #091521; border: 1px solid #28485e;
                border-radius: 13px; padding: 14px 16px;
                color: #eefaff; font-size: 13px;
                selection-background-color: #17637a;
            }
            QLineEdit#commandInput:focus { border: 1px solid #42c8de; }
            QPushButton {
                background: #122638; color: #ddecf4; border: 1px solid #29485f;
                border-radius: 12px; padding: 10px 13px;
                font-size: 10px; font-weight: 800;
            }
            QPushButton:hover { background: #1a3b52; border-color: #43819b; }
            QPushButton#primary {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #0a8eaa, stop:1 #12647f);
                border: 1px solid #37c6dc; color: #f5fdff;
                padding: 12px 16px;
            }
            QPushButton#primary:hover {
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #10a5c1, stop:1 #167994);
            }
            QPushButton#stopButton {
                background: #2b1c2a; border: 1px solid #81516a;
                color: #ffd1de;
            }
            QPushButton#navButton {
                background: transparent; border: 1px solid transparent;
                color: #91aabb; text-align: right; padding: 12px 14px;
            }
            QPushButton#navButton:hover {
                background: #112435; border: 1px solid #24445a; color: #ebfaff;
            }
            QPushButton#navActive {
                background: #103449; border: 1px solid #24647b;
                color: #79e7f2; text-align: right; padding: 12px 14px;
            }
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical { background: #09121c; width: 7px; margin: 4px; border-radius: 3px; }
            QScrollBar::handle:vertical { background: #2b5b72; min-height: 28px; border-radius: 3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
        """)

        root = QWidget()
        root.setObjectName("root")
        root.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(17, 17, 17, 17)
        shell.setSpacing(15)

        # Right navigation rail.
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(218)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 22, 16, 17)
        side.setSpacing(8)

        logo = QLabel("J  /  JARVIS")
        logo.setObjectName("brand")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(logo)
        tagline = QLabel("PERSONAL AI SYSTEM")
        tagline.setObjectName("eyebrow")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(tagline)
        side.addSpacing(28)

        group = QLabel("محیط کاری")
        group.setObjectName("metricLabel")
        side.addWidget(group)

        self.dashboard_button = QPushButton("◈    مرکز فرمان")
        self.dashboard_button.setObjectName("navActive")
        self.dashboard_button.setEnabled(False)
        side.addWidget(self.dashboard_button)

        self.files_button = QPushButton("▤    فایل‌ها و پوشه‌ها")
        self.files_button.setObjectName("navButton")
        self.files_button.clicked.connect(self.open_file_manager)
        side.addWidget(self.files_button)

        self.settings_button = QPushButton("⚙    تنظیمات هوش مصنوعی")
        self.settings_button.setObjectName("navButton")
        self.settings_button.clicked.connect(self.open_ai_settings)
        side.addWidget(self.settings_button)

        self.new_chat_button = QPushButton("＋    گفت‌وگوی تازه")
        self.new_chat_button.setObjectName("navButton")
        self.new_chat_button.clicked.connect(self.new_conversation)
        side.addWidget(self.new_chat_button)

        side.addSpacing(22)
        quick = QLabel("اقدام سریع")
        quick.setObjectName("metricLabel")
        side.addWidget(quick)
        for label, command in (
            ("▣    باز کردن نوت‌پد", "نوت پد رو باز کن"),
            ("▦    باز کردن ماشین‌حساب", "ماشین حساب رو باز کن"),
            ("⌕    جست‌وجوی وب", "جستجو هوش مصنوعی چیست"),
        ):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.clicked.connect(lambda checked=False, cmd=command: self._process_user_text(cmd))
            side.addWidget(button)

        side.addStretch(1)

        self.sidebar_status = QLabel("●  آماده به کار")
        self.sidebar_status.setObjectName("status")
        side.addWidget(self.sidebar_status)

        privacy = QLabel(
            "حالت محلی: صدا روی دستگاه پردازش می‌شود.\n"
            "حالت ابری: صدا فقط پس از توقف برای تبدیل ارسال می‌شود."
        )
        privacy.setObjectName("muted")
        privacy.setWordWrap(True)
        side.addWidget(privacy)

        # Main work area.
        content = QVBoxLayout()
        content.setSpacing(13)

        header = QFrame()
        header.setObjectName("topbar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 15, 20, 15)

        hero_box = QVBoxLayout()
        hero_box.setSpacing(3)
        eyebrow = QLabel("JARVIS DESKTOP  /  PERSONAL INTELLIGENCE")
        eyebrow.setObjectName("eyebrow")
        hero_box.addWidget(eyebrow)
        hero_title = QLabel("مرکز فرمان")
        hero_title.setObjectName("heroTitle")
        hero_box.addWidget(hero_title)
        hint = QLabel("با جارویس صحبت کن، سؤال بپرس یا برنامه‌های مجاز را اجرا کن.")
        hint.setObjectName("muted")
        hero_box.addWidget(hint)
        header_layout.addLayout(hero_box, 1)

        self.clock_label = QLabel(datetime.now().strftime("%H:%M"))
        self.clock_label.setStyleSheet("font-size:22px;font-weight:900;color:#e3f7ff;")
        header_layout.addWidget(self.clock_label)

        self.status_label = QLabel("●  آماده به کار")
        self.status_label.setObjectName("status")
        header_layout.addWidget(self.status_label)
        content.addWidget(header)

        # Small overview cards.
        overview = QHBoxLayout()
        overview.setSpacing(10)
        self.ai_status_label = QLabel("LOCAL MODE")
        self.core_ai_label = QLabel("محلی")
        self.mic_status_label = QLabel("خاموش")
        for title, value_widget in (
            ("اتصال هوش مصنوعی", self.core_ai_label),
            ("حالت تشخیص گفتار", self.mic_status_label),
        ):
            card = QFrame()
            card.setObjectName("softCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 10, 14, 10)
            card_layout.setSpacing(5)
            label = QLabel(title.upper())
            label.setObjectName("metricLabel")
            card_layout.addWidget(label)
            value_widget.setObjectName("metricValue")
            card_layout.addWidget(value_widget)
            overview.addWidget(card, 1)

        mode_card = QFrame()
        mode_card.setObjectName("softCard")
        mode_layout = QVBoxLayout(mode_card)
        mode_layout.setContentsMargins(14, 10, 14, 10)
        mode_layout.setSpacing(5)
        mode_title = QLabel("حالت ورودی صوت")
        mode_title.setObjectName("metricLabel")
        mode_layout.addWidget(mode_title)
        self.voice_mode_label = QLabel("محلی / آفلاین")
        self.voice_mode_label.setObjectName("metricValue")
        mode_layout.addWidget(self.voice_mode_label)
        overview.addWidget(mode_card, 1)
        content.addLayout(overview)

        # Chat dominates the main area; compact core and quick actions sit beside it.
        deck = QHBoxLayout()
        deck.setSpacing(13)

        chat_panel = QFrame()
        chat_panel.setObjectName("panel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(16, 15, 16, 14)
        chat_layout.setSpacing(10)

        chat_header = QHBoxLayout()
        chat_header.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        chat_title = QLabel("گفت‌وگوی زنده")
        chat_title.setObjectName("sectionTitle")
        titles.addWidget(chat_title)
        chat_hint = QLabel("گفت‌وگوی تو و پاسخ‌های جارویس")
        chat_hint.setObjectName("muted")
        titles.addWidget(chat_hint)
        chat_header.addLayout(titles, 1)
        ai_mode = QLabel("●  JARVIS READY")
        ai_mode.setObjectName("eyebrow")
        chat_header.addWidget(ai_mode)
        chat_layout.addLayout(chat_header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#1d3448;border:none;")
        chat_layout.addWidget(divider)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.messages_widget = QWidget()
        self.messages_widget.setObjectName("messagesSurface")
        self.messages_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setContentsMargins(6, 8, 8, 8)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(12)
        self.scroll.setWidget(self.messages_widget)
        chat_layout.addWidget(self.scroll, 1)
        deck.addWidget(chat_panel, 7)

        right_column = QVBoxLayout()
        right_column.setSpacing(12)

        core_panel = QFrame()
        core_panel.setObjectName("panel")
        core_layout = QVBoxLayout(core_panel)
        core_layout.setContentsMargins(14, 15, 14, 14)
        core_layout.setSpacing(8)
        core_heading = QLabel("هسته جارویس")
        core_heading.setObjectName("sectionTitle")
        core_layout.addWidget(core_heading)
        core_hint = QLabel("JARVIS CORE / LIVE STATUS")
        core_hint.setObjectName("eyebrow")
        core_layout.addWidget(core_hint)

        self.orb = OrbWidget()
        self.orb.setMinimumSize(180, 190)
        self.orb.setMaximumSize(260, 260)
        core_layout.addWidget(self.orb, 1, Qt.AlignmentFlag.AlignCenter)

        self.core_caption = QLabel("آماده دریافت فرمان")
        self.core_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.core_caption.setStyleSheet("color:#c7eaf2;font-size:12px;font-weight:800;")
        core_layout.addWidget(self.core_caption)

        self.core_ai_detail = QLabel("مغز هوش مصنوعی آماده بررسی اتصال")
        self.core_ai_detail.setObjectName("muted")
        self.core_ai_detail.setWordWrap(True)
        self.core_layout = core_layout
        core_layout.addWidget(self.core_ai_detail)
        right_column.addWidget(core_panel, 5)

        quick_panel = QFrame()
        quick_panel.setObjectName("panel")
        quick_layout = QVBoxLayout(quick_panel)
        quick_layout.setContentsMargins(14, 13, 14, 13)
        quick_layout.setSpacing(8)
        quick_title = QLabel("فرمان‌های سریع")
        quick_title.setObjectName("sectionTitle")
        quick_layout.addWidget(quick_title)
        for label, command in (
            ("باز کردن نوت‌پد", "نوت پد رو باز کن"),
            ("باز کردن اکسپلورر", "فایل اکسپلورر رو باز کن"),
            ("باز کردن ماشین‌حساب", "ماشین حساب رو باز کن"),
        ):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.clicked.connect(lambda checked=False, cmd=command: self._process_user_text(cmd))
            quick_layout.addWidget(button)
        right_column.addWidget(quick_panel, 2)

        deck.addLayout(right_column, 3)
        content.addLayout(deck, 1)

        composer = QFrame()
        composer.setObjectName("composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(11, 10, 11, 10)
        composer_layout.setSpacing(9)

        self.mic_button = QPushButton("🎙  شروع شنیدن")
        self.mic_button.setObjectName("primary")
        self.mic_button.clicked.connect(self.toggle_listening)
        composer_layout.addWidget(self.mic_button)

        self.stop_button = QPushButton("توقف و تبدیل")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_listening)
        composer_layout.addWidget(self.stop_button)

        self.input = QLineEdit()
        self.input.setObjectName("commandInput")
        self.input.setPlaceholderText("پیامت را بنویس یا با میکروفون صحبت کن…")
        self.input.returnPressed.connect(self.send_typed_command)
        composer_layout.addWidget(self.input, 1)

        send_button = QPushButton("ارسال  ➤")
        send_button.setObjectName("primary")
        send_button.clicked.connect(self.send_typed_command)
        composer_layout.addWidget(send_button)
        content.addWidget(composer)

        footer = QLabel(
            "JARVIS 0.7.1  •  در حالت ابری، صدای ضبط‌شده پس از توقف برای تبدیل گفتار ارسال می‌شود  •  فایل‌ها فقط با انتخاب تو خوانده می‌شوند"
        )
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(footer)

        shell.addLayout(content, 1)
        shell.addWidget(sidebar)
        self.setCentralWidget(root)

        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(1000)
        self._refresh_ai_status()

    def _update_clock(self) -> None:
        if hasattr(self, "clock_label"):
            self.clock_label.setText(datetime.now().strftime("%H:%M"))

    def _refresh_ai_status(self) -> None:
        connected = bool(load_api_key())
        cloud_voice = load_cloud_transcription_enabled()
        if hasattr(self, "ai_status_label"):
            self.ai_status_label.setText("AI CONNECTED" if connected else "LOCAL MODE")
        if hasattr(self, "core_ai_label"):
            self.core_ai_label.setText("متصل" if connected else "محلی")
        if hasattr(self, "voice_mode_label"):
            self.voice_mode_label.setText("ابری / دقیق‌تر" if cloud_voice and connected else "محلی / آفلاین")
        if hasattr(self, "core_ai_detail"):
            self.core_ai_detail.setText(
                "تشخیص گفتار ابری فعال است؛ صدا فقط بعد از توقف ارسال می‌شود."
                if cloud_voice and connected else
                "تشخیص گفتار محلی فعال است؛ برای دقت بیشتر، حالت ابری را در تنظیمات فعال کن."
            )

    def new_conversation(self) -> None:
        self.chat_history.clear()
        while self.messages_layout.count():
            item = self.messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._append_message(
            "JARVIS",
            "گفت‌وگوی تازه شروع شد. چطور می‌توانم کمکت کنم؟"
        )
        self.status_label.setText("●  گفت‌وگوی تازه")
        self.sidebar_status.setText("●  آماده به کار")

    def _side_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        return label

    def _append_message(self, sender: str, message: str) -> None:
        if sender == "تو":
            object_name = "userBubble"
            sender_text = "YOU"
            alignment = Qt.AlignmentFlag.AlignRight
        elif sender in ("سیستم", "راهنما"):
            object_name = "systemBubble"
            sender_text = sender.upper()
            alignment = Qt.AlignmentFlag.AlignHCenter
        else:
            object_name = "assistantBubble"
            sender_text = "JARVIS"
            alignment = Qt.AlignmentFlag.AlignLeft

        bubble = QFrame()
        bubble.setObjectName(object_name)
        bubble.setMaximumWidth(620)
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(13, 10, 13, 11)
        bubble_layout.setSpacing(5)

        sender_label = QLabel(sender_text)
        sender_label.setObjectName("bubbleSender")
        bubble_layout.addWidget(sender_label)

        body = QLabel(message)
        body.setObjectName("bubbleText")
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_layout.addWidget(body)

        self.messages_layout.addWidget(bubble, 0, alignment)
        QTimer.singleShot(
            30,
            lambda: self.scroll.verticalScrollBar().setValue(
                self.scroll.verticalScrollBar().maximum()
            )
        )

    def _show_warning(self, message: str) -> None:
        self._append_message("سیستم", message)

    def _set_listening(self, active: bool) -> None:
        self.orb.set_active(active)
        self.mic_button.setEnabled(not active and not self.cloud_processing)
        self.stop_button.setEnabled(active)
        if active:
            self.status_label.setText("●  در حال ضبط")
            self.sidebar_status.setText("●  میکروفون فعال")
            self.mic_status_label.setText("در حال ضبط")
            self.core_caption.setText("صحبت کن؛ سپس دکمه توقف و تبدیل را بزن")
            self.mic_button.setText("🎙  در حال ضبط")
        elif not self.cloud_processing:
            self.status_label.setText("●  آماده به کار")
            self.sidebar_status.setText("●  آماده به کار")
            self.mic_status_label.setText("خاموش")
            self.core_caption.setText("آماده دریافت فرمان")
            self.mic_button.setText("🎙  شروع شنیدن")

    def _set_cloud_processing(self, active: bool) -> None:
        self.cloud_processing = active
        self.mic_button.setEnabled(not active and not (self.cloud_speech_worker and self.cloud_speech_worker.isRunning()))
        self.stop_button.setEnabled(False)
        if active:
            self.status_label.setText("●  در حال تبدیل گفتار")
            self.sidebar_status.setText("●  پردازش صوت")
            self.mic_status_label.setText("در حال تبدیل")
            self.core_caption.setText("در حال تبدیل گفتار فارسی…")
        else:
            self.status_label.setText("●  آماده به کار")
            self.sidebar_status.setText("●  آماده به کار")
            self.mic_status_label.setText("ابری" if load_cloud_transcription_enabled() else "محلی")
            self.core_caption.setText("آماده دریافت فرمان")
            self.mic_button.setText("🎙  شروع شنیدن")

    @Slot(str)
    def _set_voice_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.core_caption.setText(message)

    @Slot()
    def _on_cloud_worker_finished(self) -> None:
        self.cloud_processing = False
        self.cloud_speech_worker = None
        self.mic_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status_label.setText("●  آماده به کار")
        self.sidebar_status.setText("●  آماده به کار")
        self.mic_status_label.setText("ابری" if load_cloud_transcription_enabled() else "محلی")
        self.core_caption.setText("آماده دریافت فرمان")
        self.mic_button.setText("🎙  شروع شنیدن")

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
        self.status_label.setText(f"●  می‌شنوم: {text[:45]}")
        self.core_caption.setText(f"در حال شنیدن: {text[:38]}")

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
        self.status_label.setText("●  در حال فکر کردن…")
        self.sidebar_status.setText("●  در حال پردازش")
        self.core_caption.setText("در حال پردازش درخواست تو…")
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
        self.chat_history.append({"role": "assistant", "content": answer})
        self.chat_history = self.chat_history[-12:]
        self._append_message("JARVIS", answer)
        self.voice_worker.say(answer)
        self.status_label.setText("●  آماده به کار")
        self.sidebar_status.setText("●  آماده به کار")
        self.core_caption.setText("پاسخ آماده شد")

    @Slot(str)
    def _on_ai_failed(self, error: str) -> None:
        self._append_message("JARVIS", error)
        self.voice_worker.say(error)
        self.status_label.setText("●  خطای اتصال هوش مصنوعی")
        self.sidebar_status.setText("●  بررسی اتصال")
        self.core_caption.setText("اتصال هوش مصنوعی نیاز به بررسی دارد")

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

        if any(term in text for term in ("مدیریت فایل", "فایل منیجر", "مدیریت پوشه", "فایل هام", "فایل‌ها")):
            QTimer.singleShot(0, self.open_file_manager)
            return "پنجره مدیریت فایل‌ها را باز می‌کنم. فقط پوشه‌ای که خودت انتخاب کنی بررسی می‌شود."

        app_map = {
            "فایل اکسپلورر": ("explorer.exe", "File Explorer"),
            "اکسپلورر": ("explorer.exe", "File Explorer"),
            "مدیریت وظایف": ("taskmgr.exe", "Task Manager"),
            "تسک منیجر": ("taskmgr.exe", "Task Manager"),
            "کنترل پنل": ("control.exe", "Control Panel"),
            "نوت پد": ("notepad.exe", "نوت‌پد"),
            "notepad": ("notepad.exe", "نوت‌پد"),
            "ماشین حساب": ("calc.exe", "ماشین‌حساب"),
            "حسابگر": ("calc.exe", "ماشین‌حساب"),
            "calculator": ("calc.exe", "ماشین‌حساب"),
            "نقاشی": ("mspaint.exe", "برنامه نقاشی"),
            "paint": ("mspaint.exe", "برنامه نقاشی"),
        }
        for keyword, (executable, display_name) in app_map.items():
            if keyword in text and any(v in text for v in ("باز", "اجرا", "open")):
                try:
                    subprocess.Popen([executable], shell=False)
                    return f"{display_name} باز شد."
                except OSError:
                    return f"نتوانستم {display_name} را باز کنم. ممکن است روی ویندوز نصب نباشد."

        if "مرورگر" in text or "گوگل" in text or "google" in text:
            webbrowser.open("https://www.google.com")
            return "مرورگر را روی گوگل باز کردم."
        if "یوتیوب" in text or "youtube" in text:
            webbrowser.open("https://www.youtube.com")
            return "یوتیوب در مرورگر باز شد."
        if text.startswith("جستجو ") or text.startswith("جست‌وجو ") or text.startswith("search "):
            query = text.split(" ", 1)[1] if " " in text else ""
            if query:
                webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))
                return f"نتایج جست‌وجوی {query} را باز کردم."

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


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    window = JARVISWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
