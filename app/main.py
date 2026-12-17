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
from ai_brain import AIWorker, AISettingsDialog, load_api_key, load_model
from safe_tools import FileAccessDialog
from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot, QSettings
from PySide6.QtGui import QColor, QFont, QPainter, QRadialGradient, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QVBoxLayout, QWidget, QScrollArea, QSizePolicy
)

APP_NAME = "JARVIS AI 0.6.0"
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
        self.setWindowTitle("JARVIS AI 0.6.0 | Desktop Assistant")
        self.setMinimumSize(1120, 700)
        self.resize(1360, 820)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.speech_worker: SpeechWorker | None = None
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
            QMainWindow, QWidget#root { background: #070b13; color: #e7f5ff; }
            QFrame#sidebar {
                background: #0a111d; border: 1px solid #182a3d;
                border-radius: 22px;
            }
            QFrame#topbar {
                background: #0d1724; border: 1px solid #1b3045;
                border-radius: 18px;
            }
            QFrame#panel {
                background: #0c1622; border: 1px solid #1a2e42;
                border-radius: 18px;
            }
            QFrame#innerCard {
                background: #0e1c2b; border: 1px solid #20384e;
                border-radius: 13px;
            }
            QLabel#eyebrow {
                color: #56d9ef; font-size: 10px; font-weight: 700;
                letter-spacing: 2px;
            }
            QLabel#heroTitle {
                color: #f0f8ff; font-size: 23px; font-weight: 700;
            }
            QLabel#brand {
                color: #e7faff; font-size: 22px; font-weight: 800;
                letter-spacing: 3px;
            }
            QLabel#muted { color: #7893a9; font-size: 11px; }
            QLabel#status { color: #7de8f2; font-size: 12px; font-weight: 700; }
            QLabel#sectionTitle { color: #e4f4ff; font-size: 16px; font-weight: 700; }
            QLabel#sectionHint { color: #718ba0; font-size: 10px; }
            QLabel#metricValue { color: #e5faff; font-size: 13px; font-weight: 700; }
            QLabel#metricLabel { color: #7291a7; font-size: 9px; letter-spacing: 1px; }
            QFrame#assistantBubble {
                background: #102235; border: 1px solid #1b3d56;
                border-radius: 13px;
            }
            QFrame#userBubble {
                background: #123849; border: 1px solid #24718a;
                border-radius: 13px;
            }
            QFrame#systemBubble {
                background: #151d2b; border: 1px solid #2c3949;
                border-radius: 12px;
            }
            QLabel#bubbleSender {
                color: #67dced; font-size: 9px; font-weight: 800;
                letter-spacing: 1px;
            }
            QLabel#bubbleText {
                color: #e7f4fb; font-size: 12px; line-height: 1.45;
            }
            QScrollArea { border: none; background: transparent; }
            QScrollArea QWidget#messagesSurface { background: transparent; }
            QLineEdit#commandInput {
                background: #0b1a28; border: 1px solid #24445d;
                border-radius: 13px; padding: 13px 15px;
                color: #effaff; font-size: 13px; selection-background-color: #167c98;
            }
            QLineEdit#commandInput:focus { border: 1px solid #43cfe5; }
            QPushButton {
                background: #13283a; color: #dceef8;
                border: 1px solid #27445d; border-radius: 11px;
                padding: 10px 13px; font-size: 11px; font-weight: 700;
            }
            QPushButton:hover { background: #19374e; border-color: #3a7992; }
            QPushButton#primary {
                background: #087c99; border: 1px solid #31c7e0;
                color: #f4fdff;
            }
            QPushButton#primary:hover { background: #0a93b4; }
            QPushButton#stopButton {
                background: #2a1c2a; border: 1px solid #75475e; color: #ffc2d2;
            }
            QPushButton#navButton {
                background: transparent; border: 1px solid transparent;
                color: #8ca8ba; text-align: right; padding: 12px 13px;
            }
            QPushButton#navButton:hover {
                background: #102334; border-color: #1e4057; color: #e9faff;
            }
            QPushButton#navActive {
                background: #103449; border: 1px solid #23647c;
                color: #77e7f6; text-align: right; padding: 12px 13px;
            }
            QFrame#composer {
                background: #0b1521; border: 1px solid #1a3146;
                border-radius: 17px;
            }
        """)

        root = QWidget()
        root.setObjectName("root")
        root.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(16, 16, 16, 16)
        shell.setSpacing(14)

        # Right navigation rail.
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(205)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(15, 20, 15, 16)
        side.setSpacing(8)

        logo = QLabel("J / JARVIS")
        logo.setObjectName("brand")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(logo)
        tagline = QLabel("PERSONAL INTELLIGENCE")
        tagline.setObjectName("eyebrow")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(tagline)
        side.addSpacing(25)

        nav_caption = QLabel("WORKSPACE")
        nav_caption.setObjectName("metricLabel")
        side.addWidget(nav_caption)

        self.dashboard_button = QPushButton("◈    داشبورد")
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
        quick_caption = QLabel("QUICK ACTIONS")
        quick_caption.setObjectName("metricLabel")
        side.addWidget(quick_caption)
        for label, command in (
            ("▣    باز کردن نوت‌پد", "نوت پد رو باز کن"),
            ("▦    ماشین‌حساب", "ماشین حساب رو باز کن"),
            ("⌕    جست‌وجوی وب", "جستجو هوش مصنوعی چیست"),
        ):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.clicked.connect(lambda checked=False, cmd=command: self._process_user_text(cmd))
            side.addWidget(button)

        side.addStretch(1)

        side_status = QFrame()
        side_status.setObjectName("innerCard")
        ss = QVBoxLayout(side_status)
        ss.setContentsMargins(12, 12, 12, 12)
        ss.setSpacing(5)
        status_head = QLabel("SYSTEM STATUS")
        status_head.setObjectName("eyebrow")
        ss.addWidget(status_head)
        self.sidebar_status = QLabel("●  آماده به کار")
        self.sidebar_status.setObjectName("status")
        ss.addWidget(self.sidebar_status)
        version = QLabel("JARVIS DESKTOP  /  0.6.0")
        version.setObjectName("muted")
        ss.addWidget(version)
        side.addWidget(side_status)

        privacy = QLabel("میکروفون فقط هنگام فعال‌سازی تو شنیده می‌شود.\nفایل‌ها بدون انتخاب تو ارسال نمی‌شوند.")
        privacy.setObjectName("muted")
        privacy.setWordWrap(True)
        side.addWidget(privacy)

        # Main workspace.
        main_content = QVBoxLayout()
        main_content.setSpacing(13)

        topbar = QFrame()
        topbar.setObjectName("topbar")
        top_layout = QHBoxLayout(topbar)
        top_layout.setContentsMargins(18, 13, 18, 13)
        top_layout.setSpacing(10)

        heading_box = QVBoxLayout()
        heading_box.setSpacing(3)
        eyebrow = QLabel("PERSONAL AI / DESKTOP SYSTEM")
        eyebrow.setObjectName("eyebrow")
        heading_box.addWidget(eyebrow)
        hero_title = QLabel("مرکز فرمان جارویس")
        hero_title.setObjectName("heroTitle")
        heading_box.addWidget(hero_title)
        hero_hint = QLabel("گفت‌وگو کن، فرمان بده و فضای کارت را مدیریت کن.")
        hero_hint.setObjectName("muted")
        heading_box.addWidget(hero_hint)
        top_layout.addLayout(heading_box, 1)

        self.clock_label = QLabel(datetime.now().strftime("%H:%M"))
        self.clock_label.setStyleSheet("color:#d8f6ff;font-size:20px;font-weight:700;")
        top_layout.addWidget(self.clock_label)
        self.status_label = QLabel("●  آماده به کار")
        self.status_label.setObjectName("status")
        top_layout.addWidget(self.status_label)
        main_content.addWidget(topbar)

        # Two-column control deck: chat gets most of the space; reactor is compact.
        deck = QHBoxLayout()
        deck.setSpacing(13)

        chat_panel = QFrame()
        chat_panel.setObjectName("panel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(14, 14, 14, 13)
        chat_layout.setSpacing(9)

        chat_header = QHBoxLayout()
        chat_titles = QVBoxLayout()
        chat_titles.setSpacing(2)
        chat_title = QLabel("گفت‌وگوی زنده")
        chat_title.setObjectName("sectionTitle")
        chat_titles.addWidget(chat_title)
        chat_hint = QLabel("متن و پاسخ‌های صوتی جارویس در اینجا نمایش داده می‌شوند")
        chat_hint.setObjectName("sectionHint")
        chat_titles.addWidget(chat_hint)
        chat_header.addLayout(chat_titles, 1)
        self.ai_status_label = QLabel("LOCAL MODE")
        self.ai_status_label.setObjectName("eyebrow")
        chat_header.addWidget(self.ai_status_label)
        chat_layout.addLayout(chat_header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#1b3043;border:none;")
        chat_layout.addWidget(divider)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical { background: #0a1420; width: 7px; margin: 3px; border-radius: 3px; }
            QScrollBar::handle:vertical { background: #28536a; min-height: 25px; border-radius: 3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
        """)
        self.messages_widget = QWidget()
        self.messages_widget.setObjectName("messagesSurface")
        self.messages_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setContentsMargins(5, 6, 8, 6)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(10)
        self.scroll.setWidget(self.messages_widget)
        chat_layout.addWidget(self.scroll, 1)

        deck.addWidget(chat_panel, 6)

        core_panel = QFrame()
        core_panel.setObjectName("panel")
        core_layout = QVBoxLayout(core_panel)
        core_layout.setContentsMargins(13, 14, 13, 14)
        core_layout.setSpacing(9)

        core_header = QHBoxLayout()
        core_label_box = QVBoxLayout()
        core_label = QLabel("JARVIS CORE")
        core_label.setObjectName("eyebrow")
        core_label_box.addWidget(core_label)
        core_subtitle = QLabel("هسته هوشمند و شنونده صوتی")
        core_subtitle.setObjectName("sectionHint")
        core_label_box.addWidget(core_subtitle)
        core_header.addLayout(core_label_box, 1)
        live_tag = QLabel("LIVE  ●")
        live_tag.setStyleSheet("color:#68e9bd;font-size:10px;font-weight:800;")
        core_header.addWidget(live_tag)
        core_layout.addLayout(core_header)

        self.orb = OrbWidget()
        core_layout.addWidget(self.orb, 1, Qt.AlignmentFlag.AlignCenter)

        self.core_caption = QLabel("آماده دریافت فرمان")
        self.core_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.core_caption.setStyleSheet("color:#c4e7f2;font-size:13px;font-weight:600;")
        core_layout.addWidget(self.core_caption)

        metrics = QHBoxLayout()
        metrics.setSpacing(7)
        mic_card = QFrame()
        mic_card.setObjectName("innerCard")
        mic_layout = QVBoxLayout(mic_card)
        mic_layout.setContentsMargins(9, 8, 9, 8)
        mic_title = QLabel("MICROPHONE")
        mic_title.setObjectName("metricLabel")
        mic_layout.addWidget(mic_title)
        self.mic_status_label = QLabel("خاموش")
        self.mic_status_label.setObjectName("metricValue")
        mic_layout.addWidget(self.mic_status_label)
        metrics.addWidget(mic_card, 1)

        ai_card = QFrame()
        ai_card.setObjectName("innerCard")
        ai_layout = QVBoxLayout(ai_card)
        ai_layout.setContentsMargins(9, 8, 9, 8)
        ai_title = QLabel("AI CONNECTION")
        ai_title.setObjectName("metricLabel")
        ai_layout.addWidget(ai_title)
        self.core_ai_label = QLabel("محلی")
        self.core_ai_label.setObjectName("metricValue")
        ai_layout.addWidget(self.core_ai_label)
        metrics.addWidget(ai_card, 1)
        core_layout.addLayout(metrics)

        deck.addWidget(core_panel, 4)
        main_content.addLayout(deck, 1)

        # Composer dock.
        composer = QFrame()
        composer.setObjectName("composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(10, 9, 10, 9)
        composer_layout.setSpacing(8)

        self.mic_button = QPushButton("🎙  شروع شنیدن")
        self.mic_button.setObjectName("primary")
        self.mic_button.clicked.connect(self.toggle_listening)
        composer_layout.addWidget(self.mic_button)

        self.stop_button = QPushButton("توقف")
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
        main_content.addWidget(composer)

        footer = QLabel("JARVIS v0.6.0  •  دسترسی فایل‌ها فقط با انتخاب پوشه  •  پاسخ هوش مصنوعی با اتصال API")
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_content.addWidget(footer)

        shell.addLayout(main_content, 1)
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
        if hasattr(self, "ai_status_label"):
            self.ai_status_label.setText("AI CONNECTED" if connected else "LOCAL MODE")
        if hasattr(self, "core_ai_label"):
            self.core_ai_label.setText("متصل" if connected else "محلی")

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
        self.mic_button.setEnabled(not active)
        self.stop_button.setEnabled(active)
        self.status_label.setText("●  در حال شنیدن" if active else "●  آماده به کار")
        self.sidebar_status.setText("●  میکروفون فعال" if active else "●  آماده به کار")
        self.mic_status_label.setText("فعال" if active else "خاموش")
        self.core_caption.setText("در حال دریافت صدای تو…" if active else "آماده دریافت فرمان")
        self.mic_button.setText("🎙  در حال شنیدن" if active else "🎙  شروع شنیدن")

    @Slot()
    def toggle_listening(self) -> None:
        if self.speech_worker and self.speech_worker.isRunning():
            return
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
