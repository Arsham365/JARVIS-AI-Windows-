from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout
)
from PySide6.QtCore import QThread, Signal

SERVICE_NAME = "JARVIS AI"
CREDENTIAL_USER = "openai_api_key"
DEFAULT_MODEL = "gpt-6-luna"


def load_api_key() -> str | None:
    try:
        import keyring
        return keyring.get_password(SERVICE_NAME, CREDENTIAL_USER)
    except Exception:
        return None


def load_model() -> str:
    settings = QSettings("JARVIS-AI", "JARVIS")
    model = settings.value("openai_model", DEFAULT_MODEL, type=str)
    return (model or DEFAULT_MODEL).strip()


class AISettingsDialog(QDialog):
    """Stores the API key in the Windows credential store, never in app files."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("تنظیمات هوش مصنوعی JARVIS")
        self.setMinimumWidth(440)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setStyleSheet("""
            QDialog { background: #0a1928; color: #e7f7ff; }
            QLabel { color: #d7eff8; }
            QLineEdit { background: #0c2031; border: 1px solid #24516b; border-radius: 8px; padding: 9px; color: #effcff; }
            QPushButton { background: #123b52; color: #e8fbff; border: 1px solid #28617a; border-radius: 8px; padding: 9px 14px; }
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
        form.addRow("کلید API:", self.key_input)
        form.addRow("مدل:", self.model_input)
        layout.addLayout(form)

        note = QLabel(
            "کلید با Windows Credential Manager ذخیره می‌شود. حساب API و هرگونه هزینه آن "
            "باید توسط والد یا سرپرست مدیریت شود. مدل پیش‌فرض سبک‌تر انتخاب شده است."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#8eafc2;font-size:11px;")
        layout.addWidget(note)

        clear_button = QPushButton("حذف کلید ذخیره‌شده")
        clear_button.clicked.connect(self.clear_saved_key)
        layout.addWidget(clear_button)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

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
        settings.setValue("openai_model", model)
        self.accept()

    def clear_saved_key(self) -> None:
        try:
            import keyring
            existing = keyring.get_password(SERVICE_NAME, CREDENTIAL_USER)
            if existing:
                keyring.delete_password(SERVICE_NAME, CREDENTIAL_USER)
        except Exception:
            pass
        self.key_input.clear()
        QMessageBox.information(self, "کلید حذف شد", "کلید ذخیره‌شده حذف شد.")


class AIWorker(QThread):
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, api_key: str, model: str, conversation: list[dict[str, str]]) -> None:
        super().__init__()
        self.api_key = api_key
        self.model = model
        self.conversation = conversation

    def run(self) -> None:
        try:
            from openai import OpenAI, APIConnectionError, AuthenticationError, RateLimitError

            client = OpenAI(api_key=self.api_key, timeout=35.0, max_retries=1)
            response = client.responses.create(
                model=self.model,
                instructions=(
                    "You are JARVIS, a helpful Persian-speaking desktop assistant. "
                    "Reply naturally in Persian unless the user writes in another language. "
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
            self.failed.emit("سهمیه یا محدودیت درخواست API رسیده است. وضعیت مصرف و صورتحساب را بررسی کن.")
        except APIConnectionError:
            self.failed.emit("اتصال به سرویس هوش مصنوعی برقرار نشد. اینترنت و دسترسی شبکه را بررسی کن.")
        except Exception as exc:
            self.failed.emit(f"درخواست هوش مصنوعی ناموفق بود ({type(exc).__name__}). تنظیمات مدل و اتصال را بررسی کن.")


