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
from launcher import WindowsLauncher
from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot, QSettings
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QVBoxLayout, QWidget, QScrollArea, QSizePolicy
)

APP_NAME = "JARVIS AI 0.9.1"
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


class VoiceSpectrumWidget(QWidget):
    """Minimal audio spectrum; a deliberate replacement for the oversized glowing orb."""
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(250, 116)
        self.setMaximumHeight(150)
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

        painter.setPen(QPen(QColor(76, 80, 92, 75), 1))
        painter.drawLine(18, int(mid), width - 18, int(mid))
        for x in range(22, width - 18, 30):
            painter.drawLine(x, int(mid - 4), x, int(mid + 4))

        gradient = QLinearGradient(0, 0, width, 0)
        gradient.setColorAt(0.0, QColor(224, 172, 91))
        gradient.setColorAt(0.48, QColor(174, 143, 226))
        gradient.setColorAt(1.0, QColor(113, 197, 186))

        bars = max(28, min(64, width // 7))
        gap = 3.0
        usable = width - 36
        bar_width = max(2.0, (usable - (bars - 1) * gap) / bars)
        start_x = 18.0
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


class JARVISWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("JARVIS AI 0.9.1 | Desktop Assistant")
        self.setMinimumSize(1120, 720)
        self.resize(1480, 900)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.speech_worker: SpeechWorker | None = None
        self.cloud_speech_worker: CloudTranscriptionWorker | None = None
        self.cloud_processing = False
        self.active_cloud_mode = False
        self.ai_worker: AIWorker | None = None
        self.chat_history: list[dict[str, str]] = []
        self.launcher = WindowsLauncher(extra_search_roots=self._launcher_extra_roots)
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
            QMainWindow, QWidget#root { background:#080d18; color:#eaf3ff; }
            QFrame#header {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #151e32,stop:1 #0e1626);
                border:1px solid #293852; border-radius:18px;
            }
            QFrame#chatPanel {
                background:#101827; border:1px solid #26354d; border-radius:19px;
            }
            QFrame#sidePanel {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #111d30,stop:1 #0c1422);
                border:1px solid #263850; border-radius:19px;
            }
            QFrame#card {
                background:#162238; border:1px solid #2c405e; border-radius:14px;
            }
            QFrame#composer {
                background:#101a2a; border:1px solid #344966; border-radius:17px;
            }
            QLabel#brand { color:#f3f7ff; font-size:24px; font-weight:900; letter-spacing:3px; }
            QLabel#eyebrow { color:#74d7ea; font-size:9px; font-weight:900; letter-spacing:1.8px; }
            QLabel#heroTitle { color:#f4f7ff; font-size:22px; font-weight:800; }
            QLabel#sectionTitle { color:#edf4ff; font-size:15px; font-weight:800; }
            QLabel#muted { color:#8da2bd; font-size:11px; }
            QLabel#status {
                color:#88ebcf; background:#102b2e; border:1px solid #24665e;
                border-radius:10px; padding:7px 11px; font-size:10px; font-weight:800;
            }
            QLabel#metricLabel { color:#8ea4c3; font-size:8px; font-weight:900; letter-spacing:1.2px; }
            QLabel#metricValue { color:#ecf4ff; font-size:13px; font-weight:800; }
            QLabel#bubbleSender { color:#79dced; font-size:9px; font-weight:900; letter-spacing:1px; }
            QLabel#bubbleText { color:#eaf2fc; font-size:12px; }
            QFrame#assistantBubble {
                background:#17263d; border:1px solid #304d70;
                border-left:3px solid #a48df5; border-radius:14px;
            }
            QFrame#userBubble {
                background:#133347; border:1px solid #286381;
                border-right:3px solid #58cce4; border-radius:14px;
            }
            QFrame#systemBubble {
                background:#1b2332; border:1px dashed #42516a; border-radius:12px;
            }
            QLineEdit#commandInput {
                background:#0b1422; border:1px solid #344b69; border-radius:13px;
                padding:14px 16px; color:#f0f7ff; font-size:13px;
                selection-background-color:#37678b;
            }
            QLineEdit#commandInput:focus { border:1px solid #6ad8ec; }
            QPushButton {
                background:#1b2b42; color:#e7f1ff; border:1px solid #3a526f;
                border-radius:11px; padding:10px 13px; font-size:10px; font-weight:800;
            }
            QPushButton:hover { background:#263c59; border-color:#6a8bb5; }
            QPushButton#primary {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #237c9a,stop:1 #4a65ae);
                border:1px solid #75d9ed; color:#ffffff; padding:12px 16px;
            }
            QPushButton#primary:hover {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2c9ab7,stop:1 #647ed0);
            }
            QPushButton#stopButton { background:#352235; color:#ffd2dd; border:1px solid #86566c; }
            QPushButton#quietButton { background:transparent; color:#aabbd1; border:1px solid #34435a; }
            QScrollArea { background:#101827; border:none; }
            QScrollArea QWidget#messagesSurface { background:#101827; }
            QScrollBar:vertical { background:#101827; width:7px; margin:3px; border-radius:3px; }
            QScrollBar::handle:vertical { background:#3d5d83; min-height:28px; border-radius:3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
        """)

        root = QWidget()
        root.setObjectName("root")
        root.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        page = QVBoxLayout(root)
        page.setContentsMargins(17, 15, 17, 15)
        page.setSpacing(13)

        header = QFrame()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 13, 20, 13)
        header_layout.setSpacing(10)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(2)
        brand = QLabel("JARVIS")
        brand.setObjectName("brand")
        brand_box.addWidget(brand)
        brand_caption = QLabel("DESKTOP INTELLIGENCE  /  BUILD 0.9")
        brand_caption.setObjectName("eyebrow")
        brand_box.addWidget(brand_caption)
        header_layout.addLayout(brand_box)
        header_layout.addStretch(1)

        self.clock_label = QLabel(datetime.now().strftime("%H:%M"))
        self.clock_label.setStyleSheet("color:#eaf4ff;font-size:20px;font-weight:900;padding:0 10px;")
        header_layout.addWidget(self.clock_label)

        self.status_label = QLabel("●  آماده به کار")
        self.status_label.setObjectName("status")
        header_layout.addWidget(self.status_label)

        self.new_chat_button = QPushButton("گفت‌وگوی تازه")
        self.new_chat_button.setObjectName("quietButton")
        self.new_chat_button.clicked.connect(self.new_conversation)
        header_layout.addWidget(self.new_chat_button)

        self.files_button = QPushButton("مدیریت فایل‌ها")
        self.files_button.setObjectName("quietButton")
        self.files_button.clicked.connect(self.open_file_manager)
        header_layout.addWidget(self.files_button)

        self.settings_button = QPushButton("تنظیمات")
        self.settings_button.setObjectName("quietButton")
        self.settings_button.clicked.connect(self.open_ai_settings)
        header_layout.addWidget(self.settings_button)
        page.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(13)

        chat_panel = QFrame()
        chat_panel.setObjectName("chatPanel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(18, 16, 18, 15)
        chat_layout.setSpacing(11)

        chat_header = QHBoxLayout()
        chat_heading = QVBoxLayout()
        chat_heading.setSpacing(3)
        chat_title = QLabel("فضای مکالمه")
        chat_title.setObjectName("sectionTitle")
        chat_heading.addWidget(chat_title)
        chat_subtitle = QLabel("فرمان‌ها، پرسش‌ها و پاسخ‌های صوتی اینجا نمایش داده می‌شوند.")
        chat_subtitle.setObjectName("muted")
        chat_heading.addWidget(chat_subtitle)
        chat_header.addLayout(chat_heading, 1)

        self.ai_status_pill = QLabel("●  LOCAL MODE")
        self.ai_status_pill.setObjectName("eyebrow")
        chat_header.addWidget(self.ai_status_pill)
        chat_layout.addLayout(chat_header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#2c3d56;border:none;")
        chat_layout.addWidget(divider)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("""
            QScrollArea { background-color:#101827; border:none; }
            QScrollArea > QWidget > QWidget { background-color:#101827; }
        """)
        self.messages_widget = QWidget()
        self.messages_widget.setObjectName("messagesSurface")
        self.messages_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.messages_widget.setStyleSheet("background-color:#101827;")
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setContentsMargins(7, 8, 7, 8)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(13)
        self.scroll.setWidget(self.messages_widget)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().setStyleSheet("background-color:#101827;border:none;")
        chat_layout.addWidget(self.scroll, 1)
        body.addWidget(chat_panel, 1)

        side_panel = QFrame()
        side_panel.setObjectName("sidePanel")
        side_panel.setFixedWidth(270)
        side = QVBoxLayout(side_panel)
        side.setContentsMargins(16, 17, 16, 16)
        side.setSpacing(11)

        side_logo = QLabel("J  /  CORE")
        side_logo.setObjectName("brand")
        side_logo.setStyleSheet("font-size:19px;")
        side.addWidget(side_logo)
        core_sub = QLabel("LIVE SYSTEM MONITOR")
        core_sub.setObjectName("eyebrow")
        side.addWidget(core_sub)

        self.waveform = VoiceSpectrumWidget()
        self.waveform.setMinimumSize(225, 118)
        self.waveform.setMaximumHeight(145)
        side.addWidget(self.waveform)

        self.core_caption = QLabel("آماده دریافت فرمان")
        self.core_caption.setObjectName("sectionTitle")
        self.core_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.core_caption)

        self.core_ai_detail = QLabel("سامانه آماده دریافت فرمان و اجرای برنامه‌های مجاز است.")
        self.core_ai_detail.setObjectName("muted")
        self.core_ai_detail.setWordWrap(True)
        side.addWidget(self.core_ai_detail)

        def make_metric(title: str, widget: QLabel) -> None:
            card = QFrame()
            card.setObjectName("card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 9, 12, 9)
            card_layout.setSpacing(4)
            label = QLabel(title)
            label.setObjectName("metricLabel")
            card_layout.addWidget(label)
            widget.setObjectName("metricValue")
            card_layout.addWidget(widget)
            side.addWidget(card)

        self.core_ai_label = QLabel("محلی")
        make_metric("AI CONNECTION", self.core_ai_label)

        self.mic_status_label = QLabel("خاموش")
        make_metric("MICROPHONE", self.mic_status_label)

        self.voice_mode_label = QLabel("محلی / Vosk")
        make_metric("SPEECH ENGINE", self.voice_mode_label)

        shortcuts_title = QLabel("اقدام سریع")
        shortcuts_title.setObjectName("eyebrow")
        side.addWidget(shortcuts_title)

        for label, command in (
            ("باز کردن نوت‌پد", "نوت پد رو باز کن"),
            ("باز کردن اکسپلورر", "فایل اکسپلورر رو باز کن"),
            ("باز کردن ماشین‌حساب", "ماشین حساب رو باز کن"),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, cmd=command: self._process_user_text(cmd))
            side.addWidget(button)

        side.addStretch(1)
        self.sidebar_status = QLabel("●  آماده به کار")
        self.sidebar_status.setObjectName("status")
        side.addWidget(self.sidebar_status)
        body.addWidget(side_panel)
        page.addLayout(body, 1)

        composer = QFrame()
        composer.setObjectName("composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(11, 10, 11, 10)
        composer_layout.setSpacing(9)

        self.mic_button = QPushButton("🎙  شروع ضبط")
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
        self.input.setPlaceholderText("مثلاً: «بازی GTA V رو باز کن» یا «فایل گزارش.pdf رو باز کن»")
        self.input.returnPressed.connect(self.send_typed_command)
        composer_layout.addWidget(self.input, 1)

        send_button = QPushButton("ارسال  ➤")
        send_button.setObjectName("primary")
        send_button.clicked.connect(self.send_typed_command)
        composer_layout.addWidget(send_button)
        page.addWidget(composer)

        footer = QLabel(
            "JARVIS 0.9.1  •  برنامه‌ها از میان‌برهای نصب‌شده  •  بازی‌ها از کتابخانه Steam / Epic  •  فایل‌ها از پوشه‌های کاربر"
        )
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        page.addWidget(footer)

        self.setCentralWidget(root)
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(1000)
        self._refresh_ai_status()

    def _launcher_extra_roots(self) -> list[str]:
        """Return the last folder explicitly selected in the file manager."""
        settings = QSettings("JARVIS-AI", "JARVIS")
        last_folder = settings.value("last_file_folder", "", type=str)
        return [last_folder] if last_folder else []

    def _update_clock(self) -> None:
        if hasattr(self, "clock_label"):
            self.clock_label.setText(datetime.now().strftime("%H:%M"))

    def _refresh_ai_status(self) -> None:
        connected = bool(load_api_key())
        cloud_voice = load_cloud_transcription_enabled()
        if hasattr(self, "ai_status_label"):
            self.ai_status_label.setText("API CONNECTED" if connected else "LOCAL / NO API KEY")
        if hasattr(self, "ai_status_pill"):
            self.ai_status_pill.setText("●  AI CONNECTED" if connected else "●  LOCAL MODE")
        if hasattr(self, "core_ai_label"):
            self.core_ai_label.setText("متصل" if connected else "بدون کلید API")
        if hasattr(self, "voice_mode_label"):
            self.voice_mode_label.setText(
                "ابری / gpt-transcribe" if cloud_voice and connected else "محلی / Vosk"
            )
        if hasattr(self, "core_ai_detail"):
            if cloud_voice and connected:
                self.core_ai_detail.setText(
                    "حالت ابری روشن است؛ صدای ضبط‌شده فقط پس از زدن توقف برای تبدیل به OpenAI ارسال می‌شود."
                )
            elif connected:
                self.core_ai_detail.setText(
                    "کلید API ثبت شده اما تشخیص گفتار هنوز محلی است؛ برای تغییر حالت، تنظیمات را باز کن."
                )
            else:
                self.core_ai_detail.setText(
                    "تشخیص گفتار فعلاً محلی و آفلاین است. برای حالت ابری باید کلید API با مدیریت سرپرست تنظیم و گزینه آن فعال شود."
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
        bubble.setMaximumWidth(820)
        bubble_styles = {
            "assistantBubble": "QFrame#assistantBubble{background:#17263d;border:1px solid #304d70;border-left:3px solid #a48df5;border-radius:14px;}",
            "userBubble": "QFrame#userBubble{background:#133347;border:1px solid #286381;border-right:3px solid #58cce4;border-radius:14px;}",
            "systemBubble": "QFrame#systemBubble{background:#1b2332;border:1px dashed #42516a;border-radius:12px;}",
        }
        bubble.setStyleSheet(bubble_styles[object_name])
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 11, 14, 12)
        bubble_layout.setSpacing(5)

        sender_label = QLabel(sender_text)
        sender_label.setObjectName("bubbleSender")
        sender_label.setStyleSheet("color:#79dced;font-size:9px;font-weight:900;letter-spacing:1px;background:transparent;")
        bubble_layout.addWidget(sender_label)

        body = QLabel(message)
        body.setObjectName("bubbleText")
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("color:#eaf2fc;font-size:12px;background:transparent;")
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
        self.waveform.set_active(active)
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
    """Create and close the real Qt window for CI verification of packaged startup."""
    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    window = JARVISWindow()
    window.show()
    app.processEvents()
    if not window.isVisible():
        raise RuntimeError("JARVIS main window did not become visible.")
    window.close()
    app.processEvents()
    if window.isVisible():
        raise RuntimeError("JARVIS main window did not close cleanly.")
    return 0


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    window = JARVISWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    if "--self-test" in sys.argv[1:]:
        raise SystemExit(run_startup_smoke_test())
    raise SystemExit(main())
