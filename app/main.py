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

APP_NAME = "JARVIS AI 0.5.0"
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
    """Animated JARVIS-style orb drawn with native Qt painting."""
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(250, 250)
        self.phase = 0.0
        self.active = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(35)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.update()

    def _tick(self) -> None:
        self.phase += 0.045 if self.active else 0.018
        self.update()

    def paintEvent(self, event) -> None:
        import math

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        radius = min(w, h) * 0.31

        halo = QRadialGradient(cx, cy, radius * 2.1)
        halo.setColorAt(0.0, QColor(22, 185, 225, 75 if self.active else 38))
        halo.setColorAt(0.55, QColor(15, 105, 165, 26))
        halo.setColorAt(1.0, QColor(5, 14, 28, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(halo))
        painter.drawEllipse(
            int(cx - radius * 2.1), int(cy - radius * 2.1),
            int(radius * 4.2), int(radius * 4.2)
        )

        pulse = 1.0 + (0.035 * (1 + math.sin(self.phase * 2)))
        r = radius * pulse
        for scale, alpha, width in ((1.55, 75, 2), (1.28, 125, 1.6), (1.08, 180, 1.2)):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(48, 205, 239, alpha if self.active else alpha // 2), width))
            painter.drawEllipse(
                int(cx - r * scale), int(cy - r * scale),
                int(r * scale * 2), int(r * scale * 2)
            )

        core = QRadialGradient(cx - r * 0.22, cy - r * 0.28, r * 1.6)
        core.setColorAt(0.0, QColor(142, 246, 255))
        core.setColorAt(0.28, QColor(34, 178, 222))
        core.setColorAt(0.72, QColor(12, 72, 125))
        core.setColorAt(1.0, QColor(5, 24, 53))
        painter.setPen(QPen(QColor(85, 228, 255, 210), 1.5))
        painter.setBrush(QBrush(core))
        painter.drawEllipse(int(cx - r), int(cy - r), int(r * 2), int(r * 2))

        painter.setPen(QPen(QColor(205, 250, 255, 170), 1.2))
        for i in range(32):
            angle = (i / 32) * 6.28318 + self.phase * (0.45 if self.active else 0.12)
            inner = r * 1.67
            outer = inner + (8 if i % 4 == 0 else 4)
            x1, y1 = cx + math.cos(angle) * inner, cy + math.sin(angle) * inner
            x2, y2 = cx + math.cos(angle) * outer, cy + math.sin(angle) * outer
            painter.drawLine(int(x1), int(y1), int(x2), int(y2))

        # Reactive-style waveform. It animates while listening and settles when idle.
        wave_y = min(h - 24, cy + radius * 2.0)
        wave_width = min(w * 0.72, 300)
        bars = 40
        bar_gap = 3
        bar_width = max(2, (wave_width - (bars - 1) * bar_gap) / bars)
        start_x = cx - wave_width / 2
        for index in range(bars):
            envelope = 0.22 + 0.78 * (1 - abs((index - (bars - 1) / 2) / ((bars - 1) / 2)))
            oscillation = abs(math.sin(self.phase * (1.8 if self.active else 0.45) + index * 0.47))
            amplitude = (8 + 30 * oscillation) * envelope if self.active else (3 + 4 * oscillation) * envelope
            x = start_x + index * (bar_width + bar_gap)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(50, 210, 240, 190 if self.active else 85))
            painter.drawRoundedRect(int(x), int(wave_y - amplitude / 2), int(bar_width), int(amplitude), 2, 2)
        painter.end()


class JARVISWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("JARVIS AI 0.5.0 | Desktop Assistant")
        self.setMinimumSize(900, 650)
        self.resize(1120, 760)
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
            QMainWindow, QWidget#root { background: #07111f; color: #e7f7ff; }
            QFrame#sidebar { background: #0a192a; border-left: 1px solid #16344a; }
            QFrame#topbar { background: #0a1928; border: 1px solid #17334a; border-radius: 16px; }
            QLabel#brand { color: #dcf8ff; font-size: 23px; font-weight: 700; letter-spacing: 2px; }
            QLabel#muted { color: #81a5bb; font-size: 12px; }
            QLabel#status { color: #6de8f6; font-size: 13px; font-weight: 600; }
            QFrame#chatbox { background: #0a1928; border: 1px solid #15344b; border-radius: 16px; }
            QLabel#message { background: #10283a; border: 1px solid #1c4963; border-radius: 12px; padding: 10px 13px; color: #d9f2fb; font-size: 13px; }
            QLineEdit { background: #0c2031; border: 1px solid #24516b; border-radius: 12px; padding: 13px; color: #effcff; font-size: 14px; }
            QLineEdit:focus { border: 1px solid #33c9e6; }
            QPushButton { background: #12344a; color: #e8fbff; border: 1px solid #28617a; border-radius: 12px; padding: 11px 16px; font-weight: 600; }
            QPushButton:hover { background: #17445c; }
            QPushButton#primary { background: #087c9d; border: 1px solid #24c2df; }
            QPushButton#primary:hover { background: #0b91b6; }
            QPushButton#danger { background: #3a2634; border: 1px solid #8e526d; }
            QScrollArea { border: none; background: transparent; }
        """)

        root = QWidget()
        root.setObjectName("root")
        main = QHBoxLayout(root)
        main.setContentsMargins(18, 18, 18, 18)
        main.setSpacing(14)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(205)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 20, 14, 16)
        logo = QLabel("J ◉ JARVIS")
        logo.setObjectName("brand")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(logo)
        subtitle = QLabel("PERSONAL AI ASSISTANT")
        subtitle.setObjectName("muted")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(subtitle)
        side.addSpacing(34)
        side.addWidget(self._side_label("◈   داشبورد"))
        side.addWidget(self._side_label("◉   دستیار صوتی"))
        side.addWidget(self._side_label("⌁   فرمان‌های سریع"))
        side.addStretch(1)
        side.addWidget(QLabel("نسخه 0.5.0 • آزمایشی"))
        privacy = QLabel("تشخیص صدا روی دستگاه\nمتن گفت‌وگوی AI به سرویس ارسال می‌شود")
        privacy.setObjectName("muted")
        side.addWidget(privacy)

        content = QVBoxLayout()
        content.setSpacing(14)
        topbar = QFrame()
        topbar.setObjectName("topbar")
        top = QHBoxLayout(topbar)
        top.setContentsMargins(18, 12, 18, 12)
        title_box = QVBoxLayout()
        title = QLabel("JARVIS INTERFACE")
        title.setObjectName("brand")
        title_box.addWidget(title)
        subtitle = QLabel("دستیار شخصی هوشمند برای ویندوز")
        subtitle.setObjectName("muted")
        title_box.addWidget(subtitle)
        top.addLayout(title_box)
        top.addStretch(1)
        self.status_label = QLabel("● آماده به کار")
        self.status_label.setObjectName("status")
        top.addWidget(self.status_label)
        self.files_button = QPushButton("مدیریت فایل‌ها")
        self.files_button.clicked.connect(self.open_file_manager)
        top.addWidget(self.files_button)
        self.settings_button = QPushButton("تنظیمات هوش مصنوعی")
        self.settings_button.clicked.connect(self.open_ai_settings)
        top.addWidget(self.settings_button)
        content.addWidget(topbar)

        center = QHBoxLayout()
        center.setSpacing(14)
        orb_panel = QFrame()
        orb_panel.setObjectName("chatbox")
        orb_layout = QVBoxLayout(orb_panel)
        orb_layout.setContentsMargins(12, 14, 12, 14)
        self.orb = OrbWidget()
        orb_layout.addWidget(self.orb, 1)
        orb_caption = QLabel("من آماده شنیدن فرمان تو هستم")
        orb_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        orb_caption.setStyleSheet("color:#9ed7e8; font-size:14px; padding:8px;")
        orb_layout.addWidget(orb_caption)
        center.addWidget(orb_panel, 5)

        chat_panel = QFrame()
        chat_panel.setObjectName("chatbox")
        chat_layout = QVBoxLayout(chat_panel)
        chat_layout.setContentsMargins(12, 14, 12, 12)
        chat_head = QLabel("گفت‌وگو")
        chat_head.setStyleSheet("font-size:17px;font-weight:700;color:#d9f7ff;")
        chat_layout.addWidget(chat_head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.messages_widget = QWidget()
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setSpacing(8)
        self.scroll.setWidget(self.messages_widget)
        chat_layout.addWidget(self.scroll, 1)
        center.addWidget(chat_panel, 4)
        content.addLayout(center, 1)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.mic_button = QPushButton("🎙  شروع شنیدن")
        self.mic_button.setObjectName("primary")
        self.mic_button.clicked.connect(self.toggle_listening)
        controls.addWidget(self.mic_button)
        self.stop_button = QPushButton("توقف")
        self.stop_button.setObjectName("danger")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_listening)
        controls.addWidget(self.stop_button)
        self.input = QLineEdit()
        self.input.setPlaceholderText("فرمانت را اینجا بنویس…")
        self.input.returnPressed.connect(self.send_typed_command)
        controls.addWidget(self.input, 1)
        send_button = QPushButton("ارسال")
        send_button.clicked.connect(self.send_typed_command)
        controls.addWidget(send_button)
        content.addLayout(controls)

        footer = QLabel("حریم خصوصی: صدا محلی تشخیص داده می‌شود؛ متن درخواست‌های AI به سرویس ارسال می‌شود. فایل‌ها بدون انتخاب تو ارسال نمی‌شوند.")
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(footer)

        main.addWidget(sidebar)
        main.addLayout(content, 1)
        self.setCentralWidget(root)

    def _side_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color:#a7d6e8;padding:11px 8px;border-bottom:1px solid #143349;font-size:13px;")
        return label

    def _append_message(self, sender: str, message: str) -> None:
        safe = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        label = QLabel(f"<b>{sender}</b><br>{safe}")
        label.setObjectName("message")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.messages_layout.addWidget(label)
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
        self.status_label.setText("● در حال گوش دادن" if active else "● آماده به کار")
        self.mic_button.setText("🎙  میکروفون فعال است" if active else "🎙  شروع شنیدن")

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
        self.status_label.setText(f"● می‌شنوم: {text[:45]}")

    def open_file_manager(self) -> None:
        dialog = FileAccessDialog(self)
        dialog.exec()

    def open_ai_settings(self) -> None:
        dialog = AISettingsDialog(self)
        if dialog.exec():
            if load_api_key():
                self.status_label.setText("● کلید هوش مصنوعی ذخیره شد")
                self._append_message("سیستم", "تنظیمات هوش مصنوعی ذخیره شد. حالا می‌توانی سؤال آزاد بپرسی.")
            else:
                self.status_label.setText("● حالت فرمان‌های محلی")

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
        self.status_label.setText("● در حال فکر کردن…")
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
        self.status_label.setText("● آماده به کار")

    @Slot(str)
    def _on_ai_failed(self, error: str) -> None:
        self._append_message("JARVIS", error)
        self.voice_worker.say(error)
        self.status_label.setText("● خطای اتصال هوش مصنوعی")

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
