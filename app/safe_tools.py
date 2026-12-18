from __future__ import annotations

import os
from pathlib import Path

from launcher import open_user_file
from PySide6.QtCore import Qt, QUrl, QSettings
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget,
    QListWidgetItem, QTextEdit, QFileDialog, QInputDialog, QMessageBox, QLineEdit
)

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".log", ".ini"}
MAX_PREVIEW_BYTES = 400_000


class FileAccessDialog(QDialog):
    """User-directed file access: local folder listing and safe text preview only."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("مدیریت فایل‌های JARVIS")
        self.setMinimumSize(820, 560)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.current_folder: Path | None = None

        self.setStyleSheet("""
            QDialog { background: #07111f; color: #e7f7ff; }
            QLabel { color: #d7eff8; }
            QLineEdit, QTextEdit, QListWidget {
                background: #0c2031; border: 1px solid #24516b;
                border-radius: 9px; color: #effcff; padding: 8px;
            }
            QPushButton {
                background: #123b52; color: #e8fbff; border: 1px solid #28617a;
                border-radius: 9px; padding: 9px 13px;
            }
            QPushButton:hover { background: #174b66; }
        """)

        root = QVBoxLayout(self)
        heading = QLabel("دسترسی محدود و تحت کنترل به فایل‌ها")
        heading.setStyleSheet("font-size:18px;font-weight:700;color:#e8fbff;")
        root.addWidget(heading)

        info = QLabel(
            "فقط پوشه‌ای که خودت انتخاب می‌کنی فهرست می‌شود. پیش‌نمایش فایل‌های متنی روی همین دستگاه انجام می‌شود؛ "
            "محتوای فایل‌ها خودکار برای هوش مصنوعی ارسال نمی‌شود."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color:#8eafc2;font-size:12px;")
        root.addWidget(info)

        toolbar = QHBoxLayout()
        self.choose_button = QPushButton("انتخاب پوشه")
        self.choose_button.clicked.connect(self.choose_folder)
        toolbar.addWidget(self.choose_button)
        self.open_folder_button = QPushButton("باز کردن پوشه در Explorer")
        self.open_folder_button.clicked.connect(self.open_folder)
        self.open_folder_button.setEnabled(False)
        toolbar.addWidget(self.open_folder_button)
        self.note_button = QPushButton("ساخت یادداشت در فضای JARVIS")
        self.note_button.clicked.connect(self.create_note)
        toolbar.addWidget(self.note_button)
        root.addLayout(toolbar)

        self.folder_label = QLabel("هنوز پوشه‌ای انتخاب نشده است.")
        self.folder_label.setStyleSheet("color:#68d7ef;font-size:12px;")
        root.addWidget(self.folder_label)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("فیلتر نام فایل:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("نام فایل را جست‌وجو کن…")
        self.search_input.textChanged.connect(self.refresh_list)
        search_row.addWidget(self.search_input, 1)
        root.addLayout(search_row)

        columns = QHBoxLayout()
        self.file_list = QListWidget()
        self.file_list.itemDoubleClicked.connect(self.open_item)
        self.file_list.itemClicked.connect(self.preview_item)
        columns.addWidget(self.file_list, 1)

        self.preview = QTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("برای پیش‌نمایش، یک فایل متنی را انتخاب کن.")
        columns.addWidget(self.preview, 2)
        root.addLayout(columns, 1)

        self.status = QLabel("بدون دسترسی به کل دیسک؛ فقط پوشه انتخاب‌شده بررسی می‌شود.")
        self.status.setStyleSheet("color:#8eafc2;font-size:11px;")
        root.addWidget(self.status)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close = QPushButton("بستن")
        close.clicked.connect(self.accept)
        close_row.addWidget(close)
        root.addLayout(close_row)

    def choose_folder(self) -> None:
        start = str(self.current_folder or Path.home())
        selected = QFileDialog.getExistingDirectory(self, "پوشه موردنظر را انتخاب کن", start)
        if not selected:
            return
        try:
            folder = Path(selected).resolve(strict=True)
            if not folder.is_dir():
                raise ValueError("Selected path is not a directory")
        except Exception:
            QMessageBox.warning(self, "پوشه نامعتبر", "این پوشه قابل دسترسی نیست.")
            return

        self.current_folder = folder
        QSettings("JARVIS-AI", "JARVIS").setValue("last_file_folder", str(folder))
        self.folder_label.setText(str(folder))
        self.open_folder_button.setEnabled(True)
        self.preview.clear()
        self.refresh_list()

    def refresh_list(self) -> None:
        self.file_list.clear()
        if self.current_folder is None:
            return
        query = self.search_input.text().strip().casefold()
        count = 0
        try:
            entries = sorted(
                self.current_folder.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.casefold())
            )
            for entry in entries:
                if entry.is_symlink() or (query and query not in entry.name.casefold()):
                    continue
                if not (entry.is_dir() or entry.is_file()):
                    continue
                marker = "[پوشه]" if entry.is_dir() else "[فایل]"
                item = QListWidgetItem(f"{marker}  {entry.name}")
                item.setData(Qt.ItemDataRole.UserRole, str(entry))
                self.file_list.addItem(item)
                count += 1
                if count >= 500:
                    break
            self.status.setText(f"{count} مورد نمایش داده شد. فقط همین پوشه فهرست می‌شود؛ زیرپوشه‌ها اسکن نمی‌شوند.")
        except OSError:
            self.status.setText("خواندن فهرست این پوشه ممکن نیست.")

    def _selected_path(self, item: QListWidgetItem | None) -> Path | None:
        if item is None:
            return None
        try:
            path = Path(item.data(Qt.ItemDataRole.UserRole))
            resolved = path.resolve(strict=True)
            if self.current_folder is None or resolved.parent != self.current_folder:
                return None
            if resolved.is_symlink():
                return None
            return resolved
        except Exception:
            return None

    def preview_item(self, item: QListWidgetItem) -> None:
        path = self._selected_path(item)
        if path is None:
            self.preview.clear()
            return
        if path.is_dir():
            self.preview.setPlainText("برای ورود به این پوشه دوبار کلیک کن.")
            return
        if path.suffix.casefold() not in TEXT_EXTENSIONS:
            self.preview.setPlainText(
                "پیش‌نمایش این نوع فایل فعال نیست. فقط TXT، MD، CSV، LOG و INI قابل پیش‌نمایش هستند."
            )
            return
        try:
            size = path.stat().st_size
            if size > MAX_PREVIEW_BYTES:
                self.preview.setPlainText("این فایل برای پیش‌نمایش بزرگ است (حداکثر ۴۰۰ کیلوبایت).")
                return
            self.preview.setPlainText(path.read_text(encoding="utf-8", errors="replace"))
            self.status.setText(f"پیش‌نمایش محلی: {path.name} — {size:,} بایت. محتوا به اینترنت ارسال نشده است.")
        except OSError:
            self.preview.setPlainText("خواندن این فایل ممکن نیست.")

    def open_item(self, item: QListWidgetItem) -> None:
        path = self._selected_path(item)
        if path is None:
            return
        if path.is_dir():
            self.current_folder = path
            self.folder_label.setText(str(path))
            self.preview.clear()
            self.refresh_list()
        else:
            ok, message = open_user_file(path)
            self.status.setText(message)
            if not ok:
                QMessageBox.warning(self, "بازکردن فایل", message)

    def open_folder(self) -> None:
        if self.current_folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_folder)))

    def create_note(self) -> None:
        name, ok = QInputDialog.getText(self, "یادداشت جدید", "نام یادداشت (بدون پسوند):")
        if not ok or not name.strip():
            return
        safe_name = "".join(ch for ch in name.strip() if ch.isalnum() or ch in " _-").strip()
        if not safe_name:
            QMessageBox.warning(self, "نام نامعتبر", "برای نام یادداشت از حروف و عدد استفاده کن.")
            return
        content, ok = QInputDialog.getMultiLineText(self, "محتوای یادداشت", "متن یادداشت:")
        if not ok:
            return

        workspace = Path.home() / "Documents" / "JARVIS Workspace"
        destination = workspace / f"{safe_name[:60]}.txt"
        if destination.exists():
            QMessageBox.warning(self, "نام تکراری", "یادداشتی با این نام وجود دارد؛ برای جلوگیری از بازنویسی، نام دیگری انتخاب کن.")
            return

        confirm = QMessageBox.question(
            self, "تأیید ساخت فایل",
            f"این یادداشت در مسیر زیر ساخته می‌شود:\n{destination}\n\nادامه می‌دهی؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            workspace.mkdir(parents=True, exist_ok=True)
            with destination.open("x", encoding="utf-8") as file:
                file.write(content)
            QMessageBox.information(self, "یادداشت ساخته شد", f"یادداشت در این مسیر ذخیره شد:\n{destination}")
            if self.current_folder == workspace:
                self.refresh_list()
        except OSError:
            QMessageBox.warning(self, "خطا", "ساخت یادداشت ممکن نشد. دسترسی پوشه Documents را بررسی کن.")
