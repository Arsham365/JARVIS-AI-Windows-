from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QComboBox, QCheckBox,
    QMessageBox, QPushButton, QVBoxLayout, QHBoxLayout
)

SERVICE_NAME = "JARVIS AI"
CREDENTIAL_USER = "openai_api_key"
DEFAULT_MODEL = "gpt-6-luna"


def load_api_key() -> str | None:
    try:
        import keyring
        value = keyring.get_password(SERVICE_NAME, CREDENTIAL_USER)
        return value.strip() if value else None
    except Exception:
        return None


def load_model() -> str:
    settings = QSettings("JARVIS-AI", "JARVIS")
    model = settings.value("openai_model", DEFAULT_MODEL, type=str)
    return (model or DEFAULT_MODEL).strip()


def load_cloud_transcription_enabled() -> bool:
    settings = QSettings("JARVIS-AI", "JARVIS")
    return settings.value("cloud_transcription_enabled", False, type=bool)


class APIConnectionTestWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__()
        self.api_key = api_key
        self.model = model

    def run(self) -> None:
        try:
            from openai import OpenAI, APIConnectionError, AuthenticationError, RateLimitError

            client = OpenAI(api_key=self.api_key, timeout=25.0, max_retries=0)
            response = client.responses.create(
                model=self.model,
                input="Reply with exactly one word: OK",
                max_output_tokens=16,
                store=False,
            )
            if response.output_text and response.output_text.strip():
                self.succeeded.emit("اتصال موفق است. مغز هوش مصنوعی آماده استفاده است.")
            else:
                self.failed.emit("به سرویس وصل شدیم، اما پاسخی دریافت نشد.")
        except AuthenticationError:
            self.failed.emit("کلید API معتبر نیست یا دسترسی آن فعال نیست.")
        except RateLimitError:
            self.failed.emit("محدودیت درخواست یا اعتبار API مانع تست شد. وضعیت حساب را با سرپرست بررسی کن.")
        except APIConnectionError:
            self.failed.emit("اتصال به سرویس برقرار نشد. اینترنت یا دسترسی شبکه را بررسی کن.")
        except Exception as exc:
            self.failed.emit(f"تست اتصال ناموفق بود ({type(exc).__name__}). مدل و تنظیمات را بررسی کن.")


class AISettingsDialog(QDialog):
    """Stores the API key in the Windows credential store, never in app files."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("تنظیمات هوش مصنوعی JARVIS")
        self.setMinimumWidth(460)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._test_worker: APIConnectionTestWorker | None = None
        self.setStyleSheet("""
            QDialog { background: #0a1928; color: #e7f7ff; }
            QLabel { color: #d7eff8; }
            QLineEdit { background: #0c2031; border: 1px solid #24516b; border-radius: 8px; padding: 9px; color: #effcff; }
            QPushButton { background: #123b52; color: #e8fbff; border: 1px solid #28617a; border-radius: 8px; padding: 9px 14px; }
            QPushButton:disabled { color: #7993a3; }
        """)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "برای مکالمه آزاد، کلید API لازم است. کلید را فقط در همین پنجره وارد کن؛ "
            "آن را در چت، پیام یا مخزن GitHub نفرست."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("کلید API را اینجا وارد کن")
        self.model_input = QLineEdit(load_model())
        self.voice_combo = QComboBox()
        self.voice_combo.addItem("انتخاب خودکار (اولویت با صدای فارسی)", "")
        self._populate_voice_options()
        form.addRow("کلید API:", self.key_input)
        form.addRow("مدل گفت‌وگو:", self.model_input)
        form.addRow("صدای پاسخ:", self.voice_combo)
        layout.addLayout(form)

        self.cloud_transcription_checkbox = QCheckBox(
            "تشخیص دقیق‌تر فارسی با ارسال صدای ضبط‌شده به OpenAI"
        )
        settings = QSettings("JARVIS-AI", "JARVIS")
        self.cloud_transcription_checkbox.setChecked(
            settings.value("cloud_transcription_enabled", False, type=bool)
        )
        self.cloud_transcription_checkbox.setStyleSheet(
            "QCheckBox { color:#bfeaf4; spacing:8px; padding:6px 0; }"
            "QCheckBox::indicator { width:17px; height:17px; }"
        )
        layout.addWidget(self.cloud_transcription_checkbox)

        transcription_note = QLabel(
            "در حالت ابری، میکروفون فقط هنگام فشردن شروع فعال است؛ پس از زدن توقف، حداکثر ۴۵ ثانیه صدای ضبط‌شده برای تبدیل به OpenAI فرستاده می‌شود. "
            "صدا در این برنامه روی دیسک ذخیره نمی‌شود. هزینه API جداگانه است؛ فعال‌سازی و پرداخت باید با والد یا سرپرست باشد. "
            "برای حفظ حریم خصوصی، این گزینه به‌طور پیش‌فرض خاموش است."
        )
        transcription_note.setWordWrap(True)
        transcription_note.setStyleSheet("color:#91acbf;font-size:11px;")
        layout.addWidget(transcription_note)

        note = QLabel(
            "کلید با Windows Credential Manager ذخیره می‌شود. حساب API و هرگونه هزینه آن "
            "باید توسط والد یا سرپرست مدیریت شود. تست اتصال یک درخواست کوتاه می‌فرستد و ممکن است هزینه کمی داشته باشد."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#8eafc2;font-size:11px;")
        layout.addWidget(note)

        test_row = QHBoxLayout()
        self.test_button = QPushButton("تست اتصال")
        self.test_button.clicked.connect(self.test_connection)
        self.test_status = QLabel("هنوز تست نشده")
        self.test_status.setWordWrap(True)
        self.test_status.setStyleSheet("color:#8eafc2;font-size:11px;")
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_status, 1)
        layout.addLayout(test_row)

        clear_button = QPushButton("حذف کلید ذخیره‌شده")
        clear_button.clicked.connect(self.clear_saved_key)
        layout.addWidget(clear_button)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _populate_voice_options(self) -> None:
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty("voices") or []
            engine.stop()
            settings = QSettings("JARVIS-AI", "JARVIS")
            selected_id = settings.value("speech_voice_id", "", type=str)
            for voice in voices:
                voice_id = getattr(voice, "id", "")
                name = str(getattr(voice, "name", voice_id))
                if voice_id:
                    self.voice_combo.addItem(name, voice_id)
            index = self.voice_combo.findData(selected_id)
            self.voice_combo.setCurrentIndex(index if index >= 0 else 0)
        except Exception:
            self.voice_combo.setToolTip("فهرست صداهای ویندوز قابل خواندن نبود؛ انتخاب خودکار استفاده می‌شود.")

    def test_connection(self) -> None:
        key = self.key_input.text().strip() or load_api_key()
        model = self.model_input.text().strip() or DEFAULT_MODEL
        if not key:
            self.test_status.setText("ابتدا باید کلید API را وارد کنی.")
            return
        if self._test_worker and self._test_worker.isRunning():
            return

        self.test_button.setEnabled(False)
        self.test_status.setText("در حال بررسی اتصال…")
        self._test_worker = APIConnectionTestWorker(key, model)
        self._test_worker.succeeded.connect(self._test_succeeded)
        self._test_worker.failed.connect(self._test_failed)
        self._test_worker.finished.connect(self._test_finished)
        self._test_worker.start()

    def _test_succeeded(self, message: str) -> None:
        self.test_status.setText(message)
        self.test_status.setStyleSheet("color:#70e1ac;font-size:11px;")

    def _test_failed(self, message: str) -> None:
        self.test_status.setText(message)
        self.test_status.setStyleSheet("color:#ffb58f;font-size:11px;")

    def _test_finished(self) -> None:
        self.test_button.setEnabled(True)
        self._test_worker = None

    def save(self) -> None:
        key = self.key_input.text().strip()
        model = self.model_input.text().strip() or DEFAULT_MODEL
        if key:
            try:
                import keyring
                keyring.set_password(SERVICE_NAME, CREDENTIAL_USER, key)
            except Exception:
                QMessageBox.critical(
                    self, "ذخیره امن ناموفق",
                    "Windows Credential Manager در دسترس نیست؛ کلید ذخیره نشد. "
                    "برای ایمنی، کلید را در فایل متنی ذخیره نکن."
                )
                return
        settings = QSettings("JARVIS-AI", "JARVIS")
        cloud_enabled = self.cloud_transcription_checkbox.isChecked()
        if cloud_enabled and not (key or load_api_key()):
            QMessageBox.warning(
                self,
                "کلید API لازم است",
                "برای تشخیص ابری باید کلید API در همین برنامه ذخیره شده باشد. این کار را با سرپرست انجام بده."
            )
            return

        settings.setValue("openai_model", model)
        settings.setValue("speech_voice_id", self.voice_combo.currentData() or "")
        settings.setValue("cloud_transcription_enabled", cloud_enabled)
        self.accept()

    def clear_saved_key(self) -> None:
        try:
            import keyring
            existing = keyring.get_password(SERVICE_NAME, CREDENTIAL_USER)
            if existing:
                keyring.delete_password(SERVICE_NAME, CREDENTIAL_USER)
            self.key_input.clear()
            self.test_status.setText("کلید ذخیره‌شده حذف شد.")
        except Exception:
            self.test_status.setText("حذف کلید از Windows Credential Manager انجام نشد.")



class AIWorker(QThread):
    """Sends a short conversation to the OpenAI Responses API off the UI thread."""
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, api_key: str, model: str, conversation: list[dict[str, str]]) -> None:
        super().__init__()
        self.api_key = api_key
        self.model = model
        self.conversation = conversation

    def run(self) -> None:
        try:
            from openai import (
                OpenAI,
                APIConnectionError,
                APIStatusError,
                AuthenticationError,
                RateLimitError,
            )

            client = OpenAI(api_key=self.api_key, timeout=35.0, max_retries=1)
            response = client.responses.create(
                model=self.model,
                instructions=(
                    "You are JARVIS, a helpful Persian-speaking desktop assistant. "
                    "Reply naturally in Persian unless the user writes in another language. "
                    "Use accurate, natural, standard Persian with correct grammar and punctuation. "
                    "Speak in short, easy-to-pronounce sentences. Avoid Markdown, tables, emojis, code blocks, "
                    "unnecessary English, and unexplained abbreviations unless the user asks for them. "
                    "Be clear, concise, friendly, and honest. "
                    "You cannot control the computer, place calls, access files, or perform actions. "
                    "Never claim an action was completed unless the application explicitly reports it. "
                    "Do not ask the user to reveal API keys, passwords, or private credentials."
                ),
                input=self.conversation,
                max_output_tokens=500,
                store=False,
            )
            answer = (response.output_text or "").strip()
            if not answer:
                self.failed.emit("پاسخی از سرویس دریافت نشد. دوباره امتحان کن.")
                return
            self.completed.emit(answer)
        except AuthenticationError:
            self.failed.emit("کلید API معتبر نیست یا دسترسی آن فعال نیست. تنظیمات را بررسی کن.")
        except RateLimitError:
            self.failed.emit("محدودیت درخواست یا اعتبار API رسیده است. وضعیت مصرف و صورتحساب را با سرپرست بررسی کن.")
        except APIConnectionError:
            self.failed.emit("اتصال به سرویس هوش مصنوعی برقرار نشد. اینترنت و دسترسی شبکه را بررسی کن.")
        except APIStatusError as exc:
            self.failed.emit(f"سرویس هوش مصنوعی درخواست را نپذیرفت (کد {exc.status_code}). مدل و دسترسی حساب را بررسی کن.")
        except Exception as exc:
            self.failed.emit(f"درخواست هوش مصنوعی ناموفق بود ({type(exc).__name__}). تنظیمات مدل و اتصال را بررسی کن.")
