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
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QVBoxLayout, QWidget, QScrollArea, QSizePolicy
)

APP_NAME = "JARVIS AI 0.8.0"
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
        self.setWindowTitle("JARVIS AI 0.8.0 | Desktop Assistant")
        self.setMinimumSize(1120, 720)
        self.resize(1480, 900)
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
            QMainWindow, QWidget#root { background:#0c0d11; color:#ece9e2; }
            QFrame#header { background:#15161c; border:1px solid #2b2b34; border-radius:17px; }
            QFrame#chatPanel { background:#15161d; border:1px solid #2a2a34; border-radius:18px; }
            QFrame#voicePanel { background:#17171e; border:1px solid #302d38; border-radius:17px; }
            QFrame#composer { background:#15161d; border:1px solid #34313a; border-radius:18px; }
            QFrame#statCard { background:#1c1c24; border:1px solid #33313a; border-radius:12px; }
            QLabel#brand { color:#f0ece4; font-size:23px; font-weight:900; letter-spacing:3px; }
            QLabel#eyebrow { color:#d3a75d; font-size:9px; font-weight:900; letter-spacing:2px; }
            QLabel#heroTitle { color:#f3efe8; font-size:22px; font-weight:800; }
            QLabel#sectionTitle { color:#eee9e1; font-size:15px; font-weight:800; }
            QLabel#muted { color:#89878f; font-size:11px; }
            QLabel#status {
                color:#e5c27e; background:#282219; border:1px solid #59472c;
                border-radius:10px; padding:7px 11px; font-size:10px; font-weight:800;
            }
            QLabel#metricLabel { color:#9c978f; font-size:8px; font-weight:900; letter-spacing:1.3px; }
            QLabel#metricValue { color:#ede6da; font-size:13px; font-weight:800; }
            QLabel#bubbleSender { color:#d6ad70; font-size:9px; font-weight:900; letter-spacing:1.3px; }
            QLabel#bubbleText { color:#eeeae2; font-size:12px; }
            QFrame#assistantBubble {
                background:#202129; border:1px solid #373640;
                border-left:3px solid #ad8ed1; border-radius:14px;
            }
            QFrame#userBubble {
                background:#29251f; border:1px solid #625037;
                border-right:3px solid #d5aa64; border-radius:14px;
            }
            QFrame#systemBubble {
                background:#1b1b22; border:1px dashed #514a40; border-radius:12px;
            }
            QLineEdit#commandInput {
                background:#101117; border:1px solid #3b3942; border-radius:13px;
                padding:14px 16px; color:#f4efe6; font-size:13px;
                selection-background-color:#786143;
            }
            QLineEdit#commandInput:focus { border:1px solid #d2a35c; }
            QPushButton {
                background:#22232b; color:#e8e2d9; border:1px solid #3c3a43;
                border-radius:11px; padding:10px 14px; font-size:10px; font-weight:800;
            }
            QPushButton:hover { background:#302d35; border-color:#766047; }
            QPushButton#primary {
                background:#b98542; color:#17120b; border:1px solid #e1ba7c; padding:12px 17px;
            }
            QPushButton#primary:hover { background:#d29d58; }
            QPushButton#stopButton { background:#30202a; color:#f0c1d0; border:1px solid #765264; }
            QPushButton#quietButton { background:transparent; border:1px solid #35343b; color:#aaa4a0; }
            QScrollArea { background:#15161d; border:none; }
            QScrollArea QWidget#messagesSurface { background:#15161d; }
            QScrollBar:vertical { background:#15161d; width:7px; margin:3px; border-radius:3px; }
            QScrollBar::handle:vertical { background:#58505a; min-height:28px; border-radius:3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
        """)

        root = QWidget()
        root.setObjectName("root")
        root.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        page = QVBoxLayout(root)
        page.setContentsMargins(17, 15, 17, 15)
        page.setSpacing(12)

        # Horizontal command bar replaces the full-height navigation rail.
        header = QFrame()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(19, 13, 19, 13)
        header_layout.setSpacing(10)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(2)
        brand = QLabel("JARVIS")
        brand.setObjectName("brand")
        brand_box.addWidget(brand)
        brand_caption = QLabel("PERSONAL DESKTOP INTELLIGENCE")
        brand_caption.setObjectName("eyebrow")
        brand_box.addWidget(brand_caption)
        header_layout.addLayout(brand_box)
        header_layout.addStretch(1)

        self.clock_label = QLabel(datetime.now().strftime("%H:%M"))
        self.clock_label.setStyleSheet("color:#e4d7c3;font-size:19px;font-weight:900;padding:0 10px;")
        header_layout.addWidget(self.clock_label)

        self.status_label = QLabel("●  آماده به کار")
        self.status_label.setObjectName("status")
        header_layout.addWidget(self.status_label)

        self.new_chat_button = QPushButton("گفت‌وگوی تازه")
        self.new_chat_button.setObjectName("quietButton")
        self.new_chat_button.clicked.connect(self.new_conversation)
        header_layout.addWidget(self.new_chat_button)

        self.files_button = QPushButton("فایل‌ها")
        self.files_button.setObjectName("quietButton")
        self.files_button.clicked.connect(self.open_file_manager)
        header_layout.addWidget(self.files_button)

        self.settings_button = QPushButton("تنظیمات")
        self.settings_button.setObjectName("quietButton")
        self.settings_button.clicked.connect(self.open_ai_settings)
        header_layout.addWidget(self.settings_button)
        page.addWidget(header)

        # Hero strip with a horizontal spectrum instead of a large glowing orb.
        hero = QFrame()
        hero.setObjectName("voicePanel")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(17, 10, 17, 10)
        hero_layout.setSpacing(14)

        self.waveform = VoiceSpectrumWidget()
        self.waveform.setMinimumWidth(280)
        hero_layout.addWidget(self.waveform, 2)

        hero_text = QVBoxLayout()
        hero_text.setSpacing(5)
        hero_kicker = QLabel("VOICE INTERFACE / LIVE INPUT")
        hero_kicker.setObjectName("eyebrow")
        hero_text.addWidget(hero_kicker)

        self.core_caption = QLabel("آماده دریافت فرمان")
        self.core_caption.setObjectName("heroTitle")
        hero_text.addWidget(self.core_caption)

        hero_hint = QLabel("برای صحبت، ضبط را شروع کن؛ سپس «توقف و تبدیل» را بزن.")
        hero_hint.setObjectName("muted")
        hero_hint.setWordWrap(True)
        hero_text.addWidget(hero_hint)
        hero_layout.addLayout(hero_text, 3)
        page.addWidget(hero)

        # Compact engine status makes the active recognition mode explicit.
        status_row = QHBoxLayout()
        status_row.setSpacing(9)

        def add_status_card(title: str, value_widget: QLabel) -> None:
            card = QFrame()
            card.setObjectName("statCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(13, 8, 13, 8)
            card_layout.setSpacing(3)
            label = QLabel(title)
            label.setObjectName("metricLabel")
            card_layout.addWidget(label)
            value_widget.setObjectName("metricValue")
            card_layout.addWidget(value_widget)
            status_row.addWidget(card, 1)

        self.ai_status_label = QLabel("LOCAL / NO API KEY")
        self.core_ai_label = QLabel("محلی")
        add_status_card("AI CONNECTION", self.core_ai_label)

        self.mic_status_label = QLabel("خاموش")
        add_status_card("MICROPHONE", self.mic_status_label)

        self.voice_mode_label = QLabel("محلی / آفلاین")
        add_status_card("SPEECH RECOGNITION", self.voice_mode_label)
        page.addLayout(status_row)

        # The conversation is now the primary canvas; both its frame and viewport are dark.
        chat_panel = QFrame()
        chat_panel.setObjectName("chatPanel")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(17, 14, 17, 13)
        chat_layout.setSpacing(9)

        chat_header = QHBoxLayout()
        chat_heading = QVBoxLayout()
        chat_heading.setSpacing(2)
        chat_title = QLabel("گفت‌وگو")
        chat_title.setObjectName("sectionTitle")
        chat_heading.addWidget(chat_title)
        chat_subtitle = QLabel("پیام‌های تو و پاسخ‌های جارویس")
        chat_subtitle.setObjectName("muted")
        chat_heading.addWidget(chat_subtitle)
        chat_header.addLayout(chat_heading, 1)

        self.ai_status_pill = QLabel("●  LOCAL MODE")
        self.ai_status_pill.setObjectName("eyebrow")
        chat_header.addWidget(self.ai_status_pill)
        chat_layout.addLayout(chat_header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#34323a;border:none;")
        chat_layout.addWidget(divider)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("""
            QScrollArea { background-color:#15161d; border:none; }
            QScrollArea > QWidget > QWidget { background-color:#15161d; }
        """)
        self.messages_widget = QWidget()
        self.messages_widget.setObjectName("messagesSurface")
        self.messages_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.messages_widget.setStyleSheet("background-color:#15161d;")
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setContentsMargins(7, 8, 7, 8)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(12)
        self.scroll.setWidget(self.messages_widget)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().setStyleSheet("background-color:#15161d; border:none;")
        chat_layout.addWidget(self.scroll, 1)
        page.addWidget(chat_panel, 1)

        # Composer dock.
        composer = QFrame()
        composer.setObjectName("composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(10, 9, 10, 9)
        composer_layout.setSpacing(8)

        self.mic_button = QPushButton("شروع ضبط")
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
        page.addWidget(composer)

        self.core_ai_detail = QLabel(
            "تشخیص گفتار محلی فعال است. برای دقت بیشتر، حالت ابری را در تنظیمات فعال کن."
        )
        self.core_ai_detail.setObjectName("muted")
        self.core_ai_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        page.addWidget(self.core_ai_detail)

        self.sidebar_status = self.status_label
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
        bubble.setMaximumWidth(760)
        bubble_styles = {
            "assistantBubble": "QFrame#assistantBubble{background:#202129;border:1px solid #373640;border-left:3px solid #ad8ed1;border-radius:14px;}",
            "userBubble": "QFrame#userBubble{background:#29251f;border:1px solid #625037;border-right:3px solid #d5aa64;border-radius:14px;}",
            "systemBubble": "QFrame#systemBubble{background:#1b1b22;border:1px dashed #514a40;border-radius:12px;}",
        }
        bubble.setStyleSheet(bubble_styles[object_name])
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 11, 14, 12)
        bubble_layout.setSpacing(5)

        sender_label = QLabel(sender_text)
        sender_label.setObjectName("bubbleSender")
        sender_label.setStyleSheet("color:#d6ad70;font-size:9px;font-weight:900;letter-spacing:1px;background:transparent;")
        bubble_layout.addWidget(sender_label)

        body = QLabel(message)
        body.setObjectName("bubbleText")
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("color:#eeeae2;font-size:12px;background:transparent;")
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
