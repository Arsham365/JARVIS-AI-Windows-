from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


APP_THEME_STYLESHEET = """
QToolTip {
    background: #102b41;
    color: #eafaff;
    border: 1px solid #3c95b7;
    border-radius: 7px;
    padding: 6px 9px;
    font-size: 10px;
}
QMenu {
    background: #0b1a2a;
    color: #e5f5ff;
    border: 1px solid #285773;
    border-radius: 9px;
    padding: 5px;
}
QMenu::item { padding: 8px 26px 8px 12px; border-radius: 5px; }
QMenu::item:selected { background: #164363; color: #ffffff; }
QDialog, QMessageBox, QInputDialog, QFileDialog {
    background: #071321;
    color: #e8f7ff;
}
QLabel { color: #dceefa; }
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit {
    background: #091a2b;
    color: #effaff;
    border: 1px solid #28516b;
    border-radius: 9px;
    padding: 9px 11px;
    selection-background-color: #1d7fa2;
    selection-color: #ffffff;
    min-height: 18px;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus, QTimeEdit:focus {
    border: 1px solid #5adcf1;
    background: #0b2135;
}
QLineEdit:disabled, QTextEdit:disabled, QComboBox:disabled {
    color: #6d8497;
    background: #091321;
    border-color: #1b3347;
}
QComboBox::drop-down {
    width: 30px;
    border: none;
    border-left: 1px solid #254d67;
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
}
QComboBox QAbstractItemView {
    background: #0b1d30;
    color: #e9f8ff;
    border: 1px solid #33718f;
    selection-background-color: #155071;
    outline: none;
    padding: 5px;
}
QPushButton {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #154665,stop:1 #0e2d48);
    color: #eafaff;
    border: 1px solid #327b9b;
    border-radius: 9px;
    padding: 9px 15px;
    min-height: 18px;
    font-weight: 700;
}
QPushButton:hover {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #1b6386,stop:1 #124264);
    border-color: #65dff1;
}
QPushButton:pressed {
    background: #0a2337;
    border-color: #73eaff;
    padding-top: 11px;
    padding-bottom: 7px;
}
QPushButton:disabled {
    color: #667f93;
    background: #0a1826;
    border-color: #1b3448;
}
QCheckBox, QRadioButton { color: #d8edf8; spacing: 9px; padding: 5px 2px; }
QCheckBox::indicator, QRadioButton::indicator {
    width: 17px; height: 17px; border: 1px solid #3d7993; background: #0a1a2c;
}
QCheckBox::indicator { border-radius: 5px; }
QRadioButton::indicator { border-radius: 9px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
    background: #28a9c5; border: 2px solid #8ceeff;
}
QListWidget, QTreeWidget, QTableWidget, QTreeView, QTableView {
    background: #081827;
    alternate-background-color: #0d2236;
    color: #e6f4ff;
    border: 1px solid #244c66;
    border-radius: 10px;
    padding: 7px;
    outline: none;
    gridline-color: #1e4057;
    selection-background-color: #15516e;
    selection-color: #ffffff;
}
QListWidget::item, QTreeWidget::item, QTableWidget::item {
    padding: 8px 7px; border-radius: 5px; border-bottom: 1px solid #162f44;
}
QListWidget::item:hover, QTreeWidget::item:hover { background: #112d45; }
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {
    background: #15516e; color: #ffffff;
}
QHeaderView::section {
    background: #102940;
    color: #8fe6f5;
    border: none;
    border-bottom: 1px solid #2b6682;
    padding: 8px;
    font-weight: 800;
}
QGroupBox {
    color: #91e8f5;
    border: 1px solid #244e68;
    border-radius: 10px;
    margin-top: 13px;
    padding: 13px 10px 9px 10px;
    font-weight: 800;
}
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top right;
    padding: 0 8px; color: #79def0;
}
QTabWidget::pane {
    background: #091a2a; border: 1px solid #244e68; border-radius: 9px;
}
QTabBar::tab {
    background: #0c2032; color: #94b5ca; border: 1px solid #24465d;
    border-bottom: none; border-top-left-radius: 8px; border-top-right-radius: 8px;
    padding: 9px 15px; margin-right: 3px;
}
QTabBar::tab:selected {
    color: #e9fcff; background: #16405a; border-color: #4abbd5;
}
QScrollBar:vertical {
    background: #071422; width: 9px; margin: 3px; border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: #285d78; border-radius: 4px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: #4abbd5; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; height: 0px; }
QScrollBar:horizontal {
    background: #071422; height: 9px; margin: 3px; border-radius: 4px;
}
QScrollBar::handle:horizontal {
    background: #285d78; border-radius: 4px; min-width: 28px;
}
QProgressBar {
    background: #0b1b2c; color: #e8faff; border: 1px solid #284e67;
    border-radius: 6px; text-align: center; min-height: 13px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2ac1db,stop:1 #9b83e9);
    border-radius: 5px;
}
QCalendarWidget QWidget { alternate-background-color: #0c2135; color: #dff4ff; }
QCalendarWidget QToolButton {
    color: #e4faff; background: #123650; border: 1px solid #2a617d;
    border-radius: 7px; padding: 6px;
}
QCalendarWidget QToolButton:hover { background: #1c5878; border-color: #63dff0; }
QCalendarWidget QMenu { background: #0b1a2a; }
QCalendarWidget QSpinBox {
    background: #0a1b2b; color: #eaf9ff; border: 1px solid #28516b; border-radius: 6px;
}
QCalendarWidget QAbstractItemView {
    background: #091a2b; color: #e3f5ff;
    selection-background-color: #16718e; selection-color: #ffffff; outline: none;
}
"""

DIALOG_THEME_STYLESHEET = """
QDialog#jarvisDialog {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #0b1d30,stop:0.48 #071523,stop:1 #091b2b);
    color: #e8f7ff;
    border: 1px solid #2a5f7c;
}
QFrame#jarvisDialogHeader {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #163c59,stop:0.48 #102b43,stop:1 #0c2035);
    border: 1px solid #3a829e;
    border-radius: 15px;
}
QFrame#jarvisDialogIcon {
    background: qradialgradient(cx:0.35,cy:0.28,radius:0.95,fx:0.35,fy:0.28,stop:0 #2e9fba,stop:0.55 #14506d,stop:1 #0b2238);
    border: 1px solid #75e9f8;
    border-radius: 13px;
}
QLabel#jarvisDialogIconLabel { color: #d8fbff; font-size: 22px; font-weight: 900; }
QLabel#jarvisDialogEyebrow { color: #6fe5f5; font-size: 8px; font-weight: 900; letter-spacing: 1.8px; }
QLabel#jarvisDialogTitle { color: #f0fbff; font-size: 17px; font-weight: 900; }
QLabel#jarvisDialogSubtitle { color: #a4c4d9; font-size: 9px; }
QFrame#jarvisDialogAccent {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #27799a,stop:0.48 #73e5f4,stop:1 #8d78d9);
    border: none; border-radius: 2px; max-height: 2px;
}
QFrame#jarvisDialogCard {
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #102a40,stop:1 #0a1a2b);
    border: 1px solid #244e69; border-radius: 12px;
}
"""

def install_application_theme(app: QApplication) -> None:
    """Install a unified dark holographic style for native and custom dialogs."""
    app.setStyle("Fusion")
    existing = app.styleSheet()
    app.setStyleSheet(existing + "\n" + APP_THEME_STYLESHEET)


def apply_dialog_theme(
    dialog: QDialog,
    *,
    eyebrow: str,
    title: str,
    subtitle: str,
    icon: str = "✦",
) -> QFrame:
    """Apply the shared JARVIS dialog skin and insert a reusable premium header."""
    dialog.setObjectName("jarvisDialog")
    dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    dialog.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
    dialog.setStyleSheet(
        dialog.styleSheet() + "\n" + APP_THEME_STYLESHEET + "\n" + DIALOG_THEME_STYLESHEET
    )

    layout = dialog.layout()
    if layout is None:
        layout = QVBoxLayout(dialog)
    if dialog.property("jarvisHeaderInstalled"):
        existing = dialog.findChild(QFrame, "jarvisDialogHeader")
        if existing is not None:
            return existing

    header = QFrame(dialog)
    header.setObjectName("jarvisDialogHeader")
    header_layout = QHBoxLayout(header)
    header_layout.setContentsMargins(13, 11, 13, 11)
    header_layout.setSpacing(12)

    icon_frame = QFrame(header)
    icon_frame.setObjectName("jarvisDialogIcon")
    icon_frame.setFixedSize(48, 48)
    icon_layout = QVBoxLayout(icon_frame)
    icon_layout.setContentsMargins(0, 0, 0, 0)
    icon_label = QLabel(icon)
    icon_label.setObjectName("jarvisDialogIconLabel")
    icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon_layout.addWidget(icon_label)
    header_layout.addWidget(icon_frame)

    text_layout = QVBoxLayout()
    text_layout.setSpacing(3)
    eyebrow_label = QLabel(eyebrow.upper())
    eyebrow_label.setObjectName("jarvisDialogEyebrow")
    text_layout.addWidget(eyebrow_label)
    title_label = QLabel(title)
    title_label.setObjectName("jarvisDialogTitle")
    title_label.setWordWrap(True)
    text_layout.addWidget(title_label)
    subtitle_label = QLabel(subtitle)
    subtitle_label.setObjectName("jarvisDialogSubtitle")
    subtitle_label.setWordWrap(True)
    text_layout.addWidget(subtitle_label)
    header_layout.addLayout(text_layout, 1)
    layout.insertWidget(0, header)

    accent = QFrame(dialog)
    accent.setObjectName("jarvisDialogAccent")
    accent.setFixedHeight(2)
    layout.insertWidget(1, accent)

    shadow = QGraphicsDropShadowEffect(header)
    shadow.setBlurRadius(25)
    shadow.setColor(QColor(48, 192, 230, 72))
    shadow.setOffset(0, 3)
    header.setGraphicsEffect(shadow)

    dialog.setProperty("jarvisHeaderInstalled", True)
    return header


def apply_card_glow(
    widget: QWidget,
    *,
    color: str = "#35cde8",
    blur: float = 18.0,
    alpha: int = 45,
    y_offset: float = 2.0,
) -> QGraphicsDropShadowEffect:
    """Add a soft, restrained glow to premium cards and panels."""
    qcolor = QColor(color)
    qcolor.setAlpha(max(0, min(255, int(alpha))))
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(float(blur))
    effect.setColor(qcolor)
    effect.setOffset(0.0, float(y_offset))
    widget.setGraphicsEffect(effect)
    return effect
