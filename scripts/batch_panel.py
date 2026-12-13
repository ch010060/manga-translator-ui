"""Desktop batch dashboard. Run with the same Python environment as translation."""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from enum import Enum, auto
from functools import lru_cache
from pathlib import Path
from string import Template
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PyQt6.QtCore import QProcess, QProcessEnvironment, QSettings, QTimer, QUrl, Qt, QThread, pyqtSignal, QSize, QEvent, QObject, QRectF, QPointF
from PyQt6.QtGui import QDesktopServices, QFont, QColor, QIcon, QKeySequence, QPixmap, QPainter, QPen, QPalette, QShortcut, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QAbstractItemView, QDialog, QDialogButtonBox, QSizeGrip,
    QStyle, QStyleFactory, QProxyStyle, QStyleOption, QStyleOptionSpinBox, QStyledItemDelegate, QStyleOptionViewItem, QSizePolicy,
)

import headless_batch_by_first_level_dirs as batch
from batch_job_runtime import WindowsJob, expected_outputs, output_snapshot, source_images, validate_gui_outputs as validate_outputs
from batch_retry import pending_pages
from batch_output_cleanup import archived_outputs, cleanup_completed_book, has_archive_record
from page_preview import PagePreviewDialog, collect_book_preview_pages
from taskbar_progress import TaskbarProgress


# QSpinBox is signed 32-bit. Use the full safe positive range rather than
# arbitrary workload caps; attempts=-1 is the documented unlimited sentinel.
BATCH_RANGES = {
    'concurrency': (1, 2147483647), 'batch_size': (1, 2147483647),
    'stall_timeout': (0, 2147483647), 'attempts': (-1, 2147483647),
    'timeout': (0, 2147483647), 'memory_limit': (0, 2147483647),
    'memory_percent': (0, 100), 'batch_per_restart': (0, 2147483647), 'lane_books': (0, 64),
    'lane_slots': (0, 8),
    'max_image_height': (0, 2147483647),
}
BATCH_FLAGS = ('intra_book_concurrent', 'use_subprocess', 'force')
LANE_EVENT_PREFIX = '[LANE_EVENT] '  # CLI completion receipt, one JSON object per book
LANE_STOP = '__lane__'  # stop reason for a lane leader stopped on behalf of another book
LANE_MEMORY_REQUEUES = 3  # per book, only when the book was running when the RAM limit stopped the lane
LANE_MEMORY_STREAK = 5  # consecutive RAM-limit lane exits with no book completed -> stop scheduling
LANE_TAIL_WARM_PAGES = 4  # avoid cold-starting a lane when a warm lane with spare slots is <= this many pages away
# Batch Console defaults validated on Windows RTX 5090 with Sakura server resident (-np 6):
# concurrency=3, batch_size=1, lane_books=12, lane_slots=0 (auto 3-tier dynamic strategy:
# <=3 pending books -> 3x1 isolated; 4-5 pending books -> 2x2 shared-model; >=6 pending books
# -> 3x2 shared-model filling 6/6 Sakura slots), internal pipelines enabled. GUI-only: headless
# CLI keeps its own parse_args() defaults.
GUI_DEFAULTS = {'concurrency': 3, 'batch_size': 1, 'lane_books': 12, 'lane_slots': 0,
                'intra_book_concurrent': True, 'max_image_height': 3000}


THEME = {
    'window': '#111923', 'surface': '#1b2836', 'control': '#24364a',
    'table': '#15212d', 'alternate': '#1a2a39', 'selected': '#254e72',
    'border': '#3d566e', 'separator': '#2a4054', 'primary': '#2584e8',
    'hover': '#304b65', 'pressed': '#17344f', 'disabled': '#202d3b',
    'success': '#5cdbab', 'warning': '#f0bd70', 'error': '#ff8795',
    'info': '#85c9ff', 'text': '#e7edf5', 'muted': '#9db0c6',
}

STYLE = Template("""
QWidget { color:$text; font-family:'Microsoft JhengHei UI'; font-size:13px; }
QMainWindow,QDialog { background:$window; }
QWidget#surface { background:$window; border:1px solid $border; border-radius:12px; }
QWidget#titlebar { background:#0e1720; border-bottom:1px solid $separator;
 border-top-left-radius:12px; border-top-right-radius:12px; }
QWidget#controls { background:$surface; border:1px solid $border; border-radius:8px; }
QLabel { background:transparent; }
QLabel#stats { background:#14313f; border:1px solid #326781; border-left:3px solid $info; border-radius:8px; }
QLabel#stats[tone="success"] { background:#15372f; border-color:#347c65; border-left-color:$success; }
QLabel#stats[tone="warning"] { background:#383024; border-color:#80633d; border-left-color:$warning; }
QLabel#stats[tone="error"] { background:#38232e; border-color:#86505f; border-left-color:$error; }
QLabel#summaryState { font-weight:700; font-size:14px; }
QLabel#summaryAlert { font-weight:700; font-size:12px; padding:2px 8px; border-radius:4px; }
QLabel#summaryAlert[tone="error"] { background:#592634; color:#ffb3bc; border:1px solid #a85063; }
QLabel#summaryAlert[tone="warning"] { background:#4c3b20; color:#ffd791; border:1px solid #9c793d; }
QLabel#summaryDetail { color:$muted; }
QLabel#summaryNumbers { border-left:1px solid #49718a; padding-left:14px; font-weight:600; }
QLineEdit,QSpinBox,QPlainTextEdit { background:#0d1823; color:$text; border:1px solid $border;
 border-radius:6px; padding:6px; selection-background-color:$selected; selection-color:white; }
QSpinBox { padding-right:22px; }
QSpinBox::up-button,QSpinBox::down-button { subcontrol-origin:border; width:20px; background:#1c2e41;
 border-left:1px solid $border; }
QSpinBox::up-button { subcontrol-position:top right; border-top-right-radius:5px; border-bottom:1px solid $separator; }
QSpinBox::down-button { subcontrol-position:bottom right; border-bottom-right-radius:5px; }
QSpinBox::up-button:hover,QSpinBox::down-button:hover { background:$hover; }
QSpinBox::up-button:pressed,QSpinBox::down-button:pressed { background:$pressed; }
QSpinBox::up-button:disabled,QSpinBox::down-button:disabled { background:$disabled; }
QSpinBox::up-arrow,QSpinBox::down-arrow { image:none; width:0; height:0; }
QLineEdit:focus,QSpinBox:focus { border-color:$info; }
QPushButton { color:$text; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #2c4055,stop:1 #203044);
 border:1px solid #516b84; border-radius:6px; padding:5px 8px; min-height:20px; font-size:12px; }
QPushButton:hover { background:$hover; border-color:$info; }
QPushButton:pressed,QPushButton:checked { background:$pressed; }
QPushButton#start { background:$primary; border-color:#65b3ff; color:white; font-weight:700; }
QPushButton#start:hover { background:#3697f3; }
QPushButton#stop:enabled { color:#ffd4da; border-color:#a05c67; background:#4a2833; }
QPushButton:disabled { color:#75889d; background:$disabled; border-color:#34475b; }
QPushButton[role="chip"] { padding:4px 9px; min-height:20px; border-radius:11px; font-size:12px;
 background:#162433; border-color:#354e66; color:$muted; }
QPushButton[role="chip"]:hover { color:$text; border-color:$info; background:$hover; }
QPushButton[role="chip"]:checked { background:#1d4e78; border-color:$info; color:white; font-weight:600; }
QPushButton[role="quick"] { padding:4px 8px; min-height:20px; font-size:12px; }
QTableWidget { background:$table; alternate-background-color:$alternate; color:$text;
 border:1px solid $border; border-radius:8px; selection-background-color:$selected; selection-color:white; }
QTableWidget::item { border-bottom:1px solid $separator; padding:0 4px; }
QHeaderView::section { background:#293e53; color:#c4d6e8; padding:6px; border:0;
 border-bottom:1px solid #5a738d; border-right:1px solid #526d87; font-weight:600; }
QTableWidget QTableCornerButton::section { background:#293e53; border:0; }
QPlainTextEdit { background:#0b131c; color:#b6c9dc; font-family:'Cascadia Mono','Consolas'; font-size:12px; }
QProgressBar { background:#0b1722; color:#f4f8fc; border:1px solid $border; border-radius:5px;
 text-align:center; font-weight:600; font-size:12px; min-height:22px; max-height:22px; }
QProgressBar::chunk { background:#2772b8; border-radius:4px; }
QProgressBar[tone="success"]::chunk { background:#248f6b; }
QProgressBar[tone="warning"]::chunk { background:#9e6d24; }
QProgressBar[tone="error"]::chunk { background:#b24354; }
QSplitter::handle { background:$border; height:5px; }
QScrollBar:vertical { background:#101b27; width:12px; margin:2px; }
QScrollBar::handle:vertical { background:#58728e; border-radius:4px; min-height:28px; }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
QScrollBar:horizontal { background:#101b27; height:12px; }
QScrollBar::handle:horizontal { background:#58728e; border-radius:4px; min-width:28px; }
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal { width:0; }
QCheckBox { spacing:7px; background:transparent; }
QCheckBox::indicator { width:16px; height:16px; }
QToolTip { color:$text; background:$control; border:1px solid #708da8; padding:5px; }
QGroupBox { border:1px solid $border; border-radius:8px; margin-top:10px; padding:12px 10px 8px 10px;
 font-weight:600; color:$info; }
QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 6px; }
QLabel#settingsHint { color:$muted; font-size:12px; }
QLabel#logCounterError { color:#ff9ba5; background:rgba(242,126,137,0.20);
 border:1px solid rgba(242,126,137,0.50); border-radius:8px; padding:1px 7px; font-size:11px; font-weight:600; }
QLabel#logCounterWarn { color:#f4c878; background:rgba(240,189,112,0.18);
 border:1px solid rgba(240,189,112,0.48); border-radius:8px; padding:1px 7px; font-size:11px; font-weight:600; }
QMenu { background:$surface; color:$text; border:1px solid $border; border-radius:6px; padding:4px; }
QMenu::item { padding:6px 18px 6px 12px; border-radius:4px; }
QMenu::item:selected { background:$selected; color:white; }
QMenu::item:disabled { color:#6c8096; }
QMenu::separator { height:1px; background:$separator; margin:4px 8px; }
QWidget#backendbar { background:#0d1721; border-top:1px solid $border; }
""").substitute(THEME)

ICON_PATHS = {
    'check': '<path d="M5 12l4 4L19 6"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    'error': '<circle cx="12" cy="12" r="9"/><path d="M8 8l8 8m0-8l-8 8"/>',
    'warning': '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4m0 4h.01"/>',
    'book': '<path d="M12 5v16M3 3l9 2 9-2v16l-9 2-9-2z"/>',
    'settings': '<path d="M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z"/><circle cx="12" cy="12" r="3"/>',
    'folder': '<path d="M3 7V5h7l2 2h9v13H3z"/><path d="M3 10h18"/>',
    'play': '<path d="M7 4l13 8-13 8z"/>',
    'stop': '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    'refresh': '<path d="M20 8a9 9 0 1 0 0 9M20 3v6h-6"/>',
    'target': '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 1v4m0 14v4M1 12h4m14 0h4"/>',
    'file': '<path d="M5 2h9l5 5v15H5zM14 2v6h5M8 12h8M8 16h8"/>',
    'search': '<circle cx="10" cy="10" r="6"/><path d="M15 15l6 6"/>',
    'reset': '<path d="M4 10a8 8 0 1 1 1 8M4 4v6h6"/>',
}


@lru_cache(maxsize=128)
def action_icon(name, color='#9fc8fa'):
    icon = QIcon()
    for mode, tint in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, '#677386')):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
               f'fill="none" stroke="{tint}" stroke-width="1.8" stroke-linecap="round" '
               f'stroke-linejoin="round">{ICON_PATHS[name]}</svg>')
        for scale in (1, 1.25, 1.5, 2, 3):
            pixmap = QPixmap(round(24*scale), round(24*scale))
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            QSvgRenderer(svg.encode()).render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap, mode)
    return icon


class SpinBox(QSpinBox):
    """QSpinBox with high-contrast vector chevrons on the dark theme."""
    def paintEvent(self, event):
        super().paintEvent(event)
        opt = QStyleOptionSpinBox()
        self.initStyleOption(opt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(THEME['text'] if self.isEnabled() else '#6a7f96'), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        for sub, dy in ((QStyle.SubControl.SC_SpinBoxUp, -2.0), (QStyle.SubControl.SC_SpinBoxDown, 2.0)):
            rect = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, opt, sub, self)
            if not rect.isValid():
                continue
            cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
            painter.drawPolyline([QPointF(cx - 3.5, cy - dy * 0.5),
                                  QPointF(cx, cy + dy * 0.75),
                                  QPointF(cx + 3.5, cy - dy * 0.5)])
        painter.end()


class CheckmarkStyle(QProxyStyle):
    """Visible vector checkmarks for both widgets and item-view checkboxes."""
    def drawPrimitive(self, element, option, painter, widget=None):
        if element not in (QStyle.PrimitiveElement.PE_IndicatorCheckBox,
                            QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck):
            return super().drawPrimitive(element, option, painter, widget)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(1, 1, -1, -1)
        checked = bool(option.state & QStyle.StateFlag.State_On)
        painter.setPen(QPen(QColor(THEME['info'] if checked else THEME['muted']), 1))
        painter.setBrush(QColor(THEME['primary'] if checked else THEME['window']))
        painter.drawRoundedRect(rect, 3, 3)
        if checked:
            action_icon('check', '#ffffff').paint(painter, rect)
        painter.restore()


def apply_theme(app):
    if not app.property('batchThemeInstalled'):
        app.setStyle(CheckmarkStyle(QStyleFactory.create('Fusion')))
        app.setProperty('batchThemeInstalled', True)
    palette = app.palette()
    for role, color in ((QPalette.ColorRole.Window, 'window'), (QPalette.ColorRole.Base, 'table'),
                        (QPalette.ColorRole.Text, 'text'), (QPalette.ColorRole.WindowText, 'text'),
                        (QPalette.ColorRole.Button, 'control'), (QPalette.ColorRole.ButtonText, 'text'),
                        (QPalette.ColorRole.Highlight, 'selected')):
        palette.setColor(role, QColor(THEME[color]))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def set_tone(widget, tone):
    if widget.property('tone') != tone:
        widget.setProperty('tone', tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class ElidingLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()))


class BatchSummary(QLabel):
    """One compact strip; semantic QLabel text remains available to accessibility/tests."""
    def __init__(self):
        super().__init__()
        self.setObjectName('stats')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(48)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)
        self.symbol = QLabel()
        self.symbol.setFixedSize(26, 26)
        self.state_label = QLabel()
        self.state_label.setObjectName('summaryState')
        self.alert_badge = QLabel()
        self.alert_badge.setObjectName('summaryAlert')
        self.alert_badge.hide()
        self.detail = ElidingLabel()
        self.detail.setObjectName('summaryDetail')
        self.numbers = QLabel()
        self.numbers.setObjectName('summaryNumbers')
        for widget in (self.symbol, self.state_label, self.alert_badge, self.detail, self.numbers):
            row.addWidget(widget, 1 if widget is self.detail else 0)

    def minimumSizeHint(self):
        return QSize(0, 48)

    def present(self, text, tone, icon, state, detail, numbers, alert=None):
        self.setText(text)
        self.setAccessibleName(text)
        self.setToolTip(text)
        set_tone(self, tone)
        color = THEME.get(tone, THEME['info'])
        self.symbol.setPixmap(action_icon(icon, color).pixmap(QSize(26, 26), self.devicePixelRatioF()))
        self.state_label.setText(state)
        if alert:
            alert_text, alert_tone = alert
            self.alert_badge.setText(alert_text)
            set_tone(self.alert_badge, alert_tone)
            self.alert_badge.show()
        else:
            self.alert_badge.clear()
            self.alert_badge.hide()
        self.detail.setText(detail)
        self.detail.setToolTip(detail)
        self.numbers.setText(numbers)

    def paintEvent(self, event):
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)


PROGRESS_ROLE = int(Qt.ItemDataRole.UserRole) + 1
ROW_TINT_ROLE = int(Qt.ItemDataRole.UserRole) + 2
STATUS_TONE_ROLE = int(Qt.ItemDataRole.UserRole) + 3
ROW_HEIGHT = 38
ROW_TINTS = {'info': '#173147', 'error': '#381e2a', 'warning': '#362a1a'}
STATUS_BADGE_STYLE = {
    'info': ('#8ec1ff', '#6fa7ff', (111, 167, 255, 40), (111, 167, 255, 145), True),
    'success': ('#72e0b4', '#5cdbab', (92, 219, 171, 34), (92, 219, 171, 120), True),
    'error': ('#ff9ba5', '#ff8795', (242, 126, 137, 46), (242, 126, 137, 160), True),
    'warning': ('#f4c878', '#f0bd70', (232, 187, 104, 40), (232, 187, 104, 145), True),
    'muted': ('#9aa9bc', '#8c98aa', (140, 152, 170, 26), (140, 152, 170, 90), False),
}
STATUS_PRESENTATION = {
    '待處理': ('clock', 'muted'), '排隊中': ('clock', 'muted'), '部分完成': ('clock', 'muted'),
    '未選取': ('book', 'muted'), '執行中': ('play', 'info'), '已完成': ('check', 'success'),
    '失敗': ('error', 'error'), '異常退出': ('error', 'error'), '已停止': ('stop', 'warning'),
    '清理中': ('refresh', 'warning'), '清理失敗': ('error', 'error'),
    '停滯逾時': ('clock', 'warning'), '總時間逾時': ('clock', 'warning'),
}


class RowTintDelegate(QStyledItemDelegate):
    """Paint subtle status-tinted row background and left accent stripe without overriding selection."""
    def _paint_tint(self, painter, option, index):
        if option.state & QStyle.StateFlag.State_Selected:
            return
        status_index = index.sibling(index.row(), 1)
        tint_key = status_index.data(ROW_TINT_ROLE) if status_index.isValid() else None
        if not tint_key or tint_key not in ROW_TINTS:
            return
        painter.save()
        painter.fillRect(option.rect, QColor(ROW_TINTS[tint_key]))
        if index.column() == 0:
            accent = QRectF(option.rect.left(), option.rect.top() + 2, 3, max(0, option.rect.height() - 5))
            painter.fillRect(accent, QColor(THEME[tint_key]))
        painter.restore()

    def paint(self, painter, option, index):
        self._paint_tint(painter, option, index)
        super().paint(painter, option, index)


class StatusBadgeDelegate(RowTintDelegate):
    """Paint column-1 status labels as crisp semantic pills while preserving underlying item text."""
    def paint(self, painter, option, index):
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or '')
        if not text:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        opt.icon = QIcon()
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        self._paint_tint(painter, option, index)
        tone = index.data(STATUS_TONE_ROLE) or STATUS_PRESENTATION.get(text, ('clock', 'muted'))[1]
        fg_hex, dot_hex, bg_rgba, border_rgba, show_dot = STATUS_BADGE_STYLE.get(tone, STATUS_BADGE_STYLE['muted'])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(12)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        max_pill_w = max(24.0, option.rect.width() - 12.0)
        dot_space = 13.0 if show_dot else 0.0
        horiz_pad = 18.0
        text_avail = max(12, int(max_pill_w - horiz_pad - dot_space))
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, text_avail)
        pill_w = min(max_pill_w, metrics.horizontalAdvance(elided) + horiz_pad + dot_space)
        pill_h = min(22.0, max(18.0, option.rect.height() - 8.0))
        top = option.rect.top() + (option.rect.height() - pill_h) / 2.0
        rect = QRectF(option.rect.left() + 6.0, top, pill_w, pill_h)
        radius = pill_h / 2.0
        painter.setPen(QPen(QColor(*border_rgba), 1.0))
        painter.setBrush(QColor(*bg_rgba))
        painter.drawRoundedRect(rect, radius, radius)
        text_left = rect.left() + 9.0
        if show_dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(dot_hex))
            painter.drawEllipse(QPointF(text_left + 3.5, rect.center().y()), 3.2, 3.2)
            text_left += dot_space
        painter.setPen(QColor(fg_hex))
        text_rect = QRectF(text_left, rect.top(), max(0.0, rect.right() - 8.0 - text_left), rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        painter.restore()


class BackendHealthChip(QWidget):
    """Clickable footer backend status chip with colored indicator dot."""
    clicked = pyqtSignal()

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self._clickable = True
        self.dot = QLabel()
        self.dot.setObjectName('backendDot')
        self.dot.setFixedSize(10, 10)
        self.label = label
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(7)
        row.addWidget(self.dot)
        row.addWidget(self.label, 1)
        self.set_tone('warning')
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_tone(self, tone):
        self.setProperty('tone', tone)
        color = THEME.get(tone, '#667b92')
        self.dot.setStyleSheet(f'background:{color};border-radius:5px;')

    def set_clickable(self, enabled):
        self._clickable = bool(enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PageProgressDelegate(RowTintDelegate):
    """Paint existing row data only; no filesystem work or per-tick widget creation."""
    def paint(self, painter, option, index):
        data = index.data(PROGRESS_ROLE)
        if data is None:
            return super().paint(painter, option, index)
        done, total, status = data
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        self._paint_tint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(option.rect.adjusted(12, 5, -12, 0))
        track.setHeight(5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(THEME['separator']))
        painter.drawRoundedRect(track, 2.5, 2.5)
        ratio = min(1.0, max(0.0, done/total)) if total else 0
        # 100% is not a successful exit: only the authoritative terminal status
        # can paint success green. Overwrite progress is supplied by P0 unchanged.
        tone = STATUS_PRESENTATION.get(status, ('clock', 'muted'))[1]
        painter.setBrush(QColor(THEME[tone]))
        filled = QRectF(track)
        filled.setWidth(track.width()*ratio)
        painter.drawRoundedRect(filled, 2.5, 2.5)
        painter.setPen(QColor(THEME['text']))
        text_rect = option.rect.adjusted(4, 13, -4, -2)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, f'{done} / {total}  ({int(ratio*100)}%)')
        painter.restore()


LOG_ERROR_RE = re.compile(r'(?:\b(?:ERROR|CRITICAL|FATAL)\b|Traceback|Exception:|失敗|異常退出|❌)', re.IGNORECASE)
LOG_WARNING_RE = re.compile(r'(?:\b(?:WARNING|WARN)\b|逾時|需檢查|interrupted|⚠️)', re.IGNORECASE)
LOG_SUCCESS_RE = re.compile(r'(?:Result=已完成|✅|已完成|完成\s+\d+/\d+)')
LOG_META_RE = re.compile(r'(?:\[Batch panel\]|\[LANE_EVENT\])')


def classify_log_line(line):
    """Classify one log line into 'error', 'warning', 'success', 'meta', or None.

    Structured `[LANE_EVENT]` JSON lines are classified by their parsed payload values
    rather than key names (a clean `book_done` contains `"error": null` / `"interrupted": null`).
    """
    if not line:
        return None
    at = line.find(LANE_EVENT_PREFIX)
    if at >= 0:
        payload = line[at + len(LANE_EVENT_PREFIX):]
        try:
            event, end = json.JSONDecoder().raw_decode(payload)
        except ValueError:
            event, end = None, 0
        if isinstance(event, dict):
            if event.get('error') or event.get('failed'):
                return 'error'
            if event.get('interrupted') or event.get('warnings') or event.get('event') == 'lane_exit':
                return 'warning'
            surrounding = line[:at] + payload[end:]
            if surrounding.strip():
                if LOG_ERROR_RE.search(surrounding):
                    return 'error'
                if LOG_WARNING_RE.search(surrounding):
                    return 'warning'
            return 'meta'
    line = re.sub(r'\berror\s*=\s*None(?=\s*(?:[,)]|$))|❌\s*(?:失败|失敗)\s*[:：]\s*0\b', '', line, flags=re.I)
    if LOG_ERROR_RE.search(line):
        return 'error'
    if LOG_WARNING_RE.search(line):
        return 'warning'
    if LOG_SUCCESS_RE.search(line):
        return 'success'
    if LOG_META_RE.search(line):
        return 'meta'
    return None


class LogHighlighter(QSyntaxHighlighter):
    """Lightweight line-level coloring so errors and warnings stand out in shared lane logs."""
    def __init__(self, document):
        super().__init__(document)
        self.formats = {}
        for level, color, bold in (
            ('error', THEME['error'], True),
            ('warning', THEME['warning'], False),
            ('success', THEME['success'], False),
            ('meta', THEME['info'], False),
        ):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if bold:
                fmt.setFontWeight(QFont.Weight.Bold)
            self.formats[level] = fmt

    def highlightBlock(self, text):
        level = classify_log_line(text)
        if level:
            self.setFormat(0, len(text), self.formats[level])


def decorate_buttons(parent):
    for button in parent.findChildren(QPushButton):
        text = button.text()
        name = next((name for word, name in (
            ('設定', 'settings'), ('偏好', 'settings'), ('書庫', 'folder'),
            ('開始', 'play'), ('停止', 'stop'), ('重新', 'refresh'),
            ('定位', 'target'), ('輸出', 'folder'), ('日誌', 'file'), ('還原', 'reset'),
        ) if word in text), None)
        if name:
            color = '#ff939b' if name == 'stop' else ('#ffffff' if name == 'play' else '#9fc8fa')
            button.setIcon(action_icon(name, color))
            button.setIconSize(QSize(18, 18))


class ProcessCleanup(QObject):
    """Bounded asynchronous cleanup; success requires kernel/direct exit evidence."""
    done = pyqtSignal(bool, str)
    COMMAND_MS = 3000
    VERIFY_MS = 3000

    @staticmethod
    def command_for(pid):
        return ['taskkill', '/PID', str(pid), '/T', '/F']

    def __init__(self, process, guard, parent=None):
        super().__init__(parent)
        self.process, self.guard = process, guard
        self.notes = []
        self.completed = False
        self.fallback_started = False
        self.command = QProcess(self)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.command_timeout)
        self.poll = QTimer(self)
        self.poll.setInterval(50)
        self.poll.timeout.connect(self.verify)
        self.command.finished.connect(self.command_finished)
        self.command.errorOccurred.connect(self.command_error)

    def start(self):
        pid = self.process.processId()
        if os.name == 'nt' and pid:
            self.deadline.start(self.COMMAND_MS)
            command = self.command_for(pid)
            self.command.start(command[0], command[1:])
        else:
            self.fallback('Direct process already exited or no Windows taskkill needed')

    def command_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.fallback('taskkill FailedToStart: ' + self.command.errorString())

    def command_timeout(self):
        self.command.kill()
        self.fallback('taskkill timed out')

    def command_finished(self, code, status):
        self.fallback(f'taskkill exit={code}, status={status.name}')

    def fallback(self, note):
        if self.completed or self.fallback_started:
            return
        self.fallback_started = True
        self.deadline.stop()
        self.notes.append(note)
        try:
            if self.guard is not None:
                if self.guard.active_count():
                    self.guard.terminate()
                    self.notes.append('TerminateJobObject issued; awaiting active_count=0')
            elif os.name == 'nt' and self.process.state() != QProcess.ProcessState.NotRunning:
                self.notes.append('No Windows containment handle: descendants cannot be verified')
            if self.process.state() != QProcess.ProcessState.NotRunning:
                self.process.kill()
        except Exception as exc:
            self.notes.append(f'Cleanup fallback error: {exc}')
        self.verify_until = time.monotonic() + self.VERIFY_MS / 1000
        self.poll.start()
        self.verify()

    def verify(self):
        if self.completed:
            return
        try:
            direct_gone = self.process.state() == QProcess.ProcessState.NotRunning
            tree_gone = self.guard.active_count() == 0 if self.guard is not None else os.name != 'nt'
            if direct_gone and tree_gone:
                self.finish(True, 'Verified direct process and contained descendants exited')
                return
        except Exception as exc:
            self.notes.append(f'Cleanup verification error: {exc}')
            self.finish(False, 'Unable to verify process-tree termination')
            return
        if time.monotonic() >= self.verify_until:
            self.finish(False, 'Cleanup deadline exceeded; termination NOT confirmed')

    def finish(self, ok, note):
        if self.completed:
            return
        self.completed = True
        self.poll.stop()
        self.deadline.stop()
        self.notes.append(note)
        self.done.emit(ok, '; '.join(self.notes))


class Lifecycle(Enum):
    IDLE = auto()
    PREFLIGHT = auto()
    RUNNING = auto()
    STOPPING = auto()
    ARCHIVING = auto()
    FINISHED = auto()


class OutputCleanupWorker(QThread):
    progress = pyqtSignal(str)

    def __init__(self, targets, parent):
        super().__init__(parent)
        self.targets = targets
        self.results = []

    def run(self):
        for index, book, outputs, reused in self.targets:
            self.progress.emit(f'正在清理：{book.name}')
            try:
                # Another book may have spent minutes archiving ahead of this one.
                if reused and output_snapshot(reused) != reused:
                    raise ValueError('等待清理期間既有成品已變動，保留原圖')
                final = cleanup_completed_book(book, outputs)
                self.results.append((index, final, None))
            except Exception as exc:
                self.results.append((index, (), str(exc)))


@dataclass(frozen=True)
class BackendRequest:
    generation: int
    identity: tuple
    config: Path
    endpoint: str
    content: bytes


class BackendCheck(QThread):
    result = pyqtSignal(bool, str, str)

    def __init__(self, request, parent=None):
        super().__init__(parent)
        self.request = request

    def run(self):
        try:
            data = json.loads(self.request.content)
            translator = str((data.get('translator') or {}).get('translator', '')).lower()
            if translator != 'sakura':
                self.result.emit(False, f'目前連線檢查僅支援 Sakura，設定使用 {translator or "未指定"}；請選用 Sakura 設定檔。', '')
                return
            # One request replaces the previous preflight + duplicate /models
            # fetch. Retain the CLI preflight's 4xx-reachable compatibility;
            # neither reachability nor a model list is an inference guarantee.
            url = self.request.endpoint + '/models'
            request = Request(url, headers={'Authorization': 'Bearer sk-114514'})
            models = ''
            try:
                with urlopen(request, timeout=3) as response:
                    message = f'Sakura API endpoint reachable: {url}'
                    try:
                        payload = json.load(response)
                        models = ', '.join(str(item['id']) for item in payload.get('data', [])
                                           if isinstance(item, dict) and item.get('id'))
                    except Exception as exc:
                        message += f'\n無法取得模型清單：{exc}'
            except HTTPError as exc:
                if not 400 <= exc.code < 500:
                    raise
                message = f'Sakura API endpoint reachable: {url} (HTTP {exc.code}; 未驗證推論授權)'
            self.result.emit(True, message, models)
        except Exception as exc:
            self.result.emit(False, str(exc), '')


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self.setObjectName('titlebar')
        self.setMinimumHeight(40)
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 5, 18, 5)
        for color, label, action in (
            ('#ff5f57', '關閉', window.close),
            ('#febc2e', '最小化', window.showMinimized),
            ('#28c840', '最大化／還原', self.toggle_maximized),
        ):
            button = QPushButton()
            button.setFixedSize(14, 14)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setStyleSheet(f'QPushButton {{background:{color};border:1px solid rgba(0,0,0,35);border-radius:7px;padding:0;min-height:0;min-width:0;}}')
            button.clicked.connect(action)
            row.addWidget(button)
        row.addStretch()
        title = QLabel('批次翻譯工作台')
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title.setParent(self)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption = title
        self.preferences = QPushButton('介面偏好')
        row.addWidget(self.preferences)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.caption.setGeometry(160, 0, max(0, self.width()-320), self.height())

    def toggle_maximized(self):
        if self.owner.isMaximized():
            self.owner.showNormal()
        else:
            self.owner.showMaximized()
            handle = self.owner.windowHandle()
            # Qt 6.9 Windows classifies a frameless work-area-sized window as
            # fullscreen when work area == screen. The native QWindow has already
            # completed the requested maximize, but QWidget can retain FullScreen.
            # Reconcile only that observed mismatch through Qt; do not fake a
            # maximized boolean, change geometry, or discard Qt's restore geometry.
            # See doc/agent/GUI_V2_REVIEW_REPORT.md (local V15 probe evidence).
            if (sys.platform == 'win32' and self.owner.isFullScreen()
                    and handle is not None
                    and handle.windowState() == Qt.WindowState.WindowMaximized):
                self.owner.setWindowState(Qt.WindowState.WindowMaximized)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.owner.windowHandle():
            self.owner.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        self.toggle_maximized()


def retry_outputs(book, outputs):
    pending = pending_pages(book / 'result')
    if not pending:
        return set()
    sources = source_images(book)
    if len(sources) != len(outputs) or not pending.issubset(p.name for p in sources):
        raise ValueError(f'{book.name} 的待重翻清單與原圖不符')
    return {out for src, out in zip(sources, outputs) if src.name in pending}


def validation_baseline(job, force):
    baseline = job.get('baseline', {})
    if force:
        return baseline
    baseline = job.get('retry_baseline', baseline)
    return {p: baseline[p] for p in job.get('retry_outputs', ()) if p in baseline}


class CompletionDialog(QDialog):
    def __init__(self, parent, metrics, cleanup):
        super().__init__(parent)
        self.setWindowTitle('批次翻譯報告')
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(460)
        failures = metrics['failed']
        warnings = metrics['warning_pages']
        errors = cleanup[2] if cleanup else 0
        issues = []
        if failures:
            issues.append(f"翻譯失敗 {failures} 本")
        if warnings:
            issues.append(f"翻譯警告 {metrics['warnings']} 本（{warnings} 頁）")
        if errors:
            issues.append(f"清理失敗 {errors} 本")
        if failures:
            tone, heading = 'error', '批次結束，部分作品翻譯失敗' if failures < metrics['books'] else '本批翻譯失敗'
        elif issues:
            tone, heading = 'warning', '翻譯完成，請檢查結果'
        else:
            tone, heading = 'success', '全部翻譯完成'
        color = THEME[tone]
        self.setAccessibleName(heading)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(18)
        header = QHBoxLayout()
        header.setSpacing(14)
        badge = QLabel()
        symbol = ICON_PATHS['check' if tone == 'success' else tone]
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
               f'<circle cx="24" cy="24" r="23" fill="{color}" fill-opacity=".12"/>'
               f'<g transform="translate(9 9) scale(1.25)" fill="none" stroke="{color}" '
               f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{symbol}</g></svg>')
        pix = QPixmap(168, 168)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        QSvgRenderer(svg.encode()).render(painter)
        painter.end()
        pix.setDevicePixelRatio(3)
        badge.setPixmap(pix)
        header.addWidget(badge)
        text = QVBoxLayout()
        title = QLabel(heading)
        title.setStyleSheet(f'color:{color}; font-size:20px; font-weight:700')
        text.addWidget(title)
        detail = QLabel('  ·  '.join(issues) if issues else '沒有失敗或警告')
        detail.setStyleSheet(f"color:{THEME['muted'] if not issues else THEME['text']}")
        detail.setWordWrap(True)
        text.addWidget(detail)
        header.addLayout(text, 1)
        layout.addLayout(header)

        card = QWidget()
        card.setObjectName('resultMetrics')
        card.setStyleSheet("QWidget#resultMetrics {background:%s; border-radius:9px;}" % THEME['surface'])
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 14, 14, 14)
        for caption, value in (
            ('完成本數', f"{metrics['completed']} / {metrics['books']}"),
            ('輸出頁數', f"{metrics['pages_done']} / {metrics['pages_total']}"),
            ('總耗時', metrics['elapsed']),
        ):
            column = QVBoxLayout()
            label = QLabel(caption)
            label.setStyleSheet(f"color:{THEME['muted']}")
            number = QLabel(value)
            number.setStyleSheet('font-size:19px; font-weight:700')
            for item in (label, number):
                column.addWidget(item, alignment=Qt.AlignmentFlag.AlignCenter)
            row.addLayout(column, 1)
        layout.addWidget(card)
        if cleanup:
            line = QHBoxLayout()
            line.addWidget(QLabel('自動清理'))
            line.addStretch()
            line.setSpacing(16)
            for count, name, tint in zip(cleanup, ('成功', '跳過', '失敗'), ('success', 'text', 'error')):
                label = QLabel(f'{name} {count} 本')
                label.setStyleSheet(f"color:{THEME[tint if count else 'muted']}")
                line.addWidget(label)
            layout.addLayout(line)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton('關閉')
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        primary = close
        if issues:
            primary = QPushButton('查看問題作品')
            primary.clicked.connect(self.show_issues)
            buttons.addWidget(primary)
        primary.setObjectName('start')
        primary.setDefault(True)
        primary.setMinimumWidth(96)
        layout.addLayout(buttons)

    def show_issues(self):
        panel = self.parentWidget()
        panel.search.clear()
        panel.filter_buttons['attention'].click()
        self.accept()


class Panel(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Translation Atelier | Batch Console')
        self.resize(1220, 840)
        self.setMinimumSize(980, 600)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.settings = QSettings('MangaTranslator', 'BatchPanel')
        self.defaults = {**vars(batch.parse_args(['--root', '.'])), **GUI_DEFAULTS}
        self.advanced = {key: self.defaults[key] for key in (
            'attempts', 'timeout', 'memory_limit', 'memory_percent', 'batch_per_restart',
            'lane_books', 'lane_slots', 'intra_book_concurrent', 'use_subprocess', 'max_image_height')}
        self.follow = self.settings.value('follow', False, type=bool)
        self.notify = self.settings.value('notify', True, type=bool)
        self.auto_scan = self.settings.value('auto_scan', True, type=bool)
        self.log_follow = self.settings.value('log_follow', True, type=bool)
        self.backend_ok = False
        self.backend_worker = None
        self.pending_start = False
        self.pending_identity = None
        self.pending_selection = None
        self.lifecycle = Lifecycle.IDLE
        self.closing = False
        self.backend_generation = 0
        self.backend_request = None
        self.queued_check = None
        self.backend_identity = None
        self.backend_reply = None
        self.run_generation = 0
        self.run_jobs = ()
        self.run_process_limit = None
        self.run_lane_slots = None
        self.scanned_root = None
        self.jobs = []
        self.running = False
        self.started = 0.0
        self.ended = None
        self.batch_stopped = False
        self.memory_wait_since = None
        self.cleaners = []
        self.archive_worker = None
        self.archive_attempted = False
        self.archive_progress = ''
        self.archive_summary = ''
        self.archive_counts = None
        self.run_cleanup_enabled = False
        container = QWidget()
        container.setObjectName('surface')
        self.setCentralWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 0, 12, 14)
        layout.setSpacing(8)
        self.titlebar = TitleBar(self)
        self.titlebar.preferences.clicked.connect(self.preferences)
        layout.addWidget(self.titlebar)
        self.controls = QWidget()
        self.controls.setObjectName('controls')
        form = QFormLayout(self.controls)
        form.setContentsMargins(12, 8, 12, 8)
        form.setVerticalSpacing(6)
        self.root = QLineEdit(str(self.settings.value('root', '')))
        root_row = QHBoxLayout()
        root_row.addWidget(self.root)
        browse = QPushButton('選擇書庫')
        browse.clicked.connect(self.choose_root)
        root_row.addWidget(browse)
        form.addRow('書庫目錄', root_row)
        self.config = QLineEdit(str(self.settings.value('config', batch.resolve_default_config_path())))
        config_row = QHBoxLayout()
        config_row.addWidget(self.config)
        config_button = QPushButton('選擇設定檔')
        config_button.clicked.connect(self.choose_config)
        config_row.addWidget(config_button)
        form.addRow('翻譯設定', config_row)
        options = QHBoxLayout()
        self.concurrent = self.spin(options, '同時處理', *BATCH_RANGES['concurrency'], self.defaults['concurrency'])
        self.batch_size = self.spin(options, '批次大小', *BATCH_RANGES['batch_size'], self.defaults['batch_size'])
        self.stall = self.spin(options, '停滯上限（秒，0 關閉）', *BATCH_RANGES['stall_timeout'], self.defaults['stall_timeout'])
        self.force = QCheckBox('覆寫既有輸出')
        self.force.setChecked(self.defaults['force'])
        self.force.setParent(self)
        self.force.hide()
        options.addStretch()
        form.addRow(options)
        self.cleanup_outputs = QCheckBox('批次結束後清理原圖與中間產物（永久刪除，選項會記住）')
        self.cleanup_outputs.setObjectName('cleanup_outputs')
        self.cleanup_outputs.setToolTip('僅清理本批次確認成功的作品，保留根目錄成品與 translation_map.json。\n'
                                       '等所有程序退出才執行；停止批次時不清理。清理後無法以原圖重譯。')
        self.cleanup_outputs.setChecked(self.settings.value('cleanup_outputs', False, type=bool))
        self.cleanup_outputs.toggled.connect(lambda value: self.settings.setValue('cleanup_outputs', value))
        form.addRow(self.cleanup_outputs)
        # Keep the library visible on displays with limited logical height.
        # Optional controls expand in place without changing the task layout.
        form.setRowVisible(1, False)
        form.setRowVisible(2, False)
        expand_controls = QPushButton('展開常用參數')
        expand_controls.setCheckable(True)
        def toggle_controls(expanded):
            form.setRowVisible(1, expanded)
            form.setRowVisible(2, expanded)
            expand_controls.setText('收合常用參數' if expanded else '展開常用參數')
        expand_controls.toggled.connect(toggle_controls)
        root_row.addWidget(expand_controls)
        layout.addWidget(self.controls)
        backend_row = QHBoxLayout()
        self.backend_status = ElidingLabel()
        self.backend_status.setText('正在檢查翻譯後端…')
        self.backend_status.setWordWrap(False)
        self.backend_status.setToolTip('連線成功只代表服務可達，不保證模型能正常完成翻譯。')
        self.backend_chip = BackendHealthChip(self.backend_status)
        self.backend_chip.clicked.connect(self._on_backend_chip_clicked)
        self.backend_dot = self.backend_chip.dot
        backend_row.addWidget(self.backend_chip, 1)
        self.retry_backend = QPushButton('重新檢查')
        self.retry_backend.hide()
        self.retry_backend.clicked.connect(lambda: self.check_backend())
        backend_row.addWidget(self.retry_backend)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.scan_button = QPushButton('掃描書庫')
        self.scan_button.clicked.connect(self.scan)
        self.start_button = QPushButton('開始翻譯')
        self.start_button.setObjectName('start')
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton('停止所有工作')
        self.stop_button.setObjectName('stop')
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        for button in (self.scan_button, self.start_button, self.stop_button):
            actions.addWidget(button)
        self.clear_button = QPushButton('清空任務')
        self.clear_button.setToolTip('清空面板清單與進度；不刪除原圖、輸出或日誌檔案。')
        self.clear_button.setIcon(action_icon('reset'))
        self.clear_button.clicked.connect(self.clear_tasks)
        actions.addWidget(self.clear_button)
        actions.addStretch()
        self.batch_settings_button = QPushButton('批次設定')
        self.batch_settings_button.clicked.connect(self.batch_settings)
        actions.addWidget(self.batch_settings_button)
        locate = QPushButton('定位執行中')
        locate.clicked.connect(self.locate_running)
        actions.addWidget(locate)
        self.open_output_button = QPushButton('開啟所選輸出')
        self.open_output_button.clicked.connect(self.open_result)
        actions.addWidget(self.open_output_button)
        self.open_log_button = QPushButton('查看完整日誌')
        self.open_log_button.clicked.connect(self.open_log)
        actions.addWidget(self.open_log_button)
        layout.addLayout(actions)
        self.stats = BatchSummary()
        layout.addWidget(self.stats)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜尋書名…')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(140)
        self.search.addAction(action_icon('search'), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.filter_books)
        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(6)
        filter_bar.addWidget(self.search, 1)
        self.active_filter = 'all'
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons = {}
        for key, label in (('all', '全部'), ('running', '執行中'), ('attention', '失敗・警告'),
                           ('pending', '未完成'), ('done', '已完成')):
            chip = QPushButton(label)
            chip.setObjectName(f'filter_{key}')
            chip.setProperty('role', 'chip')
            chip.setCheckable(True)
            chip.setChecked(key == 'all')
            chip.clicked.connect(lambda _checked=False, k=key: self.set_status_filter(k))
            self.filter_group.addButton(chip)
            self.filter_buttons[key] = chip
            filter_bar.addWidget(chip)
        self.select_all_button = QPushButton('全選')
        self.select_none_button = QPushButton('全不選')
        self.select_pending_button = QPushButton('選未完成')
        for button, mode, tip in (
            (self.select_all_button, 'all', '勾選目前篩選結果中的全部書籍'),
            (self.select_none_button, 'none', '取消勾選目前篩選結果中的書籍'),
            (self.select_pending_button, 'pending', '只勾選目前篩選結果中尚未完成的書籍'),
        ):
            button.setObjectName(f'select_{mode}')
            button.setProperty('role', 'quick')
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, m=mode: self.apply_selection(m))
            filter_bar.addWidget(button)
        layout.addLayout(filter_bar)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.content_splitter = splitter
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['書籍', '狀態', '輸出進度', '經過時間'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setMinimumSectionSize(80)
        for col, width in ((1, 196), (2, 240), (3, 96)):
            self.table.setColumnWidth(col, width)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.horizontalHeader().setFixedHeight(32)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setItemDelegate(RowTintDelegate(self.table))
        self.table.setItemDelegateForColumn(1, StatusBadgeDelegate(self.table))
        self.table.setItemDelegateForColumn(2, PageProgressDelegate(self.table))
        self.empty_overlay = QWidget(self.table.viewport())
        self.empty_overlay.setObjectName('emptyOverlay')
        self.empty_overlay.setStyleSheet('background:transparent;')
        empty_box = QVBoxLayout(self.empty_overlay)
        empty_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.setSpacing(6)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.addWidget(self.empty_icon)
        self.empty_title = QLabel()
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setStyleSheet('font-size:14px;font-weight:600;color:#dce7f3;')
        empty_box.addWidget(self.empty_title)
        self.empty_subtitle = QLabel()
        self.empty_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_subtitle.setStyleSheet(f"color:{THEME['muted']};")
        empty_box.addWidget(self.empty_subtitle)
        self.empty_reset_button = QPushButton('重設搜尋與篩選')
        self.empty_reset_button.setObjectName('empty_reset_button')
        self.empty_reset_button.clicked.connect(self.reset_view_filters)
        self.empty_reset_button.hide()
        empty_box.addWidget(self.empty_reset_button, alignment=Qt.AlignmentFlag.AlignCenter)
        self.table.model().rowsInserted.connect(lambda *_a: self.update_empty_overlay())
        self.table.model().rowsRemoved.connect(lambda *_a: self.update_empty_overlay())
        self.table.verticalScrollBar().sliderPressed.connect(self.pause_follow)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.show_log)
        self.table.cellDoubleClicked.connect(lambda row, _col: self.open_result_for(row))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_table_menu)
        self.table.itemChanged.connect(lambda item: self.update_summary() if item.column() == 0 else None)
        splitter.addWidget(self.table)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1500)
        self.log.setPlaceholderText('選取書籍，查看最近的執行日誌。完整日誌保存在 result/batch_logs。')
        self.log_highlighter = LogHighlighter(self.log.document())
        splitter.addWidget(self.log)
        self.log.hide()
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([600, 0])
        layout.addWidget(splitter, 1)
        log_bar = QHBoxLayout()
        log_bar.setSpacing(12)
        self.log_toggle = QCheckBox('顯示執行日誌')
        self.log_toggle.toggled.connect(self.toggle_log)
        log_bar.addWidget(self.log_toggle)
        self.log_errors_only = QCheckBox('僅顯示錯誤／警告')
        self.log_errors_only.setObjectName('log_errors_only')
        self.log_errors_only.setToolTip('只顯示包含 ERROR / WARNING / 逾時 / 失敗 / 需檢查 的日誌列')
        self.log_errors_only.toggled.connect(self.show_log)
        self.log_errors_only.hide()
        log_bar.addWidget(self.log_errors_only)
        self.log_error_badge = QLabel()
        self.log_error_badge.setObjectName('logCounterError')
        self.log_error_badge.hide()
        log_bar.addWidget(self.log_error_badge)
        self.log_warn_badge = QLabel()
        self.log_warn_badge.setObjectName('logCounterWarn')
        self.log_warn_badge.hide()
        log_bar.addWidget(self.log_warn_badge)
        log_bar.addStretch()
        layout.addLayout(log_bar)
        self.overall = QProgressBar()
        self.overall.setFormat('等待開始')
        layout.addWidget(self.overall)
        self.backend_bar = QWidget()
        self.backend_bar.setObjectName('backendbar')
        backend_row.setContentsMargins(10, 5, 10, 5)
        self.backend_bar.setLayout(backend_row)
        layout.addWidget(self.backend_bar)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1500)
        self.check_delay = QTimer(self)
        self.check_delay.setSingleShot(True)
        self.check_delay.setInterval(500)
        self.check_delay.timeout.connect(self.check_backend)
        self.config.textChanged.connect(self.config_changed)
        QTimer.singleShot(0, self.check_backend)
        self.taskbar = TaskbarProgress()
        self._shortcuts = [
            QShortcut(QKeySequence('Ctrl+F'), self, activated=self.focus_search),
            QShortcut(QKeySequence('Escape'), self, activated=self.clear_search_shortcut),
            QShortcut(QKeySequence('F5'), self, activated=self.rescan_shortcut),
        ]
        decorate_buttons(self)
        for widget in [self, *self.findChildren(QWidget)]:
            widget.setMouseTracking(True)
            widget.installEventFilter(self)
        self.sync_ui()

    def has_owned_processes(self):
        return getattr(self, 'archive_worker', None) is not None or any(job.get('process') is not None or job.get('guard') is not None
                   or job.get('cleanup') is not None for job in self.jobs)

    def can_edit_jobs(self):
        return (not self.closing and self.lifecycle in (Lifecycle.IDLE, Lifecycle.FINISHED)
                and not self.pending_start and not self.has_owned_processes())

    def transition(self, state):
        legal = {
            Lifecycle.IDLE: {Lifecycle.PREFLIGHT, Lifecycle.RUNNING},
            Lifecycle.PREFLIGHT: {Lifecycle.IDLE, Lifecycle.FINISHED, Lifecycle.RUNNING},
            Lifecycle.RUNNING: {Lifecycle.STOPPING, Lifecycle.ARCHIVING, Lifecycle.FINISHED},
            Lifecycle.STOPPING: {Lifecycle.FINISHED},
            Lifecycle.ARCHIVING: {Lifecycle.FINISHED},
            Lifecycle.FINISHED: {Lifecycle.IDLE, Lifecycle.PREFLIGHT, Lifecycle.RUNNING},
        }
        if state != self.lifecycle and state not in legal[self.lifecycle]:
            raise RuntimeError(f'Illegal lifecycle transition: {self.lifecycle.name} -> {state.name}')
        self.lifecycle = state
        self.running = state in (Lifecycle.RUNNING, Lifecycle.ARCHIVING)
        self.sync_ui()

    def sync_ui(self):
        editable = self.can_edit_jobs()
        checking = self.backend_worker is not None or self.queued_check is not None
        self.controls.setEnabled(editable)
        self.batch_settings_button.setEnabled(editable)
        self.scan_button.setEnabled(editable)
        self.clear_button.setEnabled(editable)
        for button in (self.select_all_button, self.select_none_button, self.select_pending_button):
            button.setEnabled(editable and bool(self.jobs))
        self.start_button.setEnabled(editable and (self.backend_ok or checking))
        self.stop_button.setEnabled(self.has_owned_processes() and
                                    any(j.get('process') is not None and j.get('cleanup') is None for j in self.jobs))
        self.retry_backend.setEnabled(editable and not checking)
        self.backend_chip.set_clickable(editable and not checking)
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                flags = item.flags()
                item.setFlags(flags | Qt.ItemFlag.ItemIsUserCheckable if editable and not self.jobs[row].get('archive_protected')
                              else flags & ~Qt.ItemFlag.ItemIsUserCheckable)
        self.update_row_actions()
        self.update_empty_overlay()
        self.update_summary()

    def update_row_actions(self):
        row = self.table.currentRow()
        has_row = 0 <= row < len(self.jobs)
        self.open_output_button.setEnabled(has_row)
        self.open_log_button.setEnabled(has_row and bool(self.jobs[row].get('path')))

    def active_strategy_text(self):
        lane_books = self.advanced.get('lane_books', 0)
        if not lane_books:
            return f'並發 {self.concurrent.value()}'
        procs = self.run_process_limit or self.concurrent.value()
        slots = self.run_lane_slots or max(1, int(self.advanced.get('lane_slots', 1) or 1))
        return f'策略 {procs}×{slots}（{procs * slots} 槽）' if slots > 1 else f'策略 {procs}×1（獨立 Lane）'

    def update_summary(self):
        """Presentation only. Current-run values come exclusively from batch_metrics."""
        if self.lifecycle == Lifecycle.ARCHIVING:
            self.present_summary('整批翻譯已結束，成品清理中…', 'info', 'refresh', '成品清理中',
                                 self.archive_progress, '請等待清理完成，勿關閉程式')
            return
        if self.lifecycle == Lifecycle.PREFLIGHT:
            self.present_summary('檢查翻譯後端中…', 'info', 'refresh', '檢查中',
                               '正在確認翻譯後端，尚未開始處理', '')
            return
        if not self.run_jobs or not self.started:
            total = sum(job['total'] for job in self.jobs)
            selected = [job for row, job in enumerate(self.jobs)
                        if row < self.table.rowCount() and self.table.item(row, 0) is not None
                        and self.table.item(row, 0).checkState() == Qt.CheckState.Checked]
            text = f'READY    {len(self.jobs)} 本書籍 / {total} 頁'
            self.present_summary(text, 'info', 'book', 'READY',
                               f'已掃描 {len(self.jobs)} 本書籍（共 {total} 頁）' if self.jobs else '選擇書庫以載入書籍',
                               f'已選 {len(selected)} 本 · {sum(job["total"] for job in selected)} 頁')
            return
        metrics = self.batch_metrics()
        numbers = f'{metrics["completed"]} / {metrics["books"]} 本 · {metrics["pages_done"]} / {metrics["pages_total"]} 頁'
        parts = [self.active_strategy_text(), f'{metrics["running"]} 本處理中', f'耗時 {metrics["elapsed"]}']
        if self.ended is None and self.started:
            elapsed_sec = max(0.0, time.monotonic() - self.started)
            pages_made = metrics['pages_updated'] if self.options.force else metrics['pages_added']
            remaining = max(0, metrics['pages_total'] - metrics['pages_done'])
            if elapsed_sec >= 5 and pages_made > 0:
                rate = pages_made * 60.0 / elapsed_sec
                eta = batch.elapsed_text(0, remaining * elapsed_sec / pages_made) if remaining > 0 else '00:00'
                parts.append(f'{rate:.1f} 頁/分 · 剩餘約 {eta}')
        detail = ' · '.join(parts)
        tone, icon, state = 'info', 'play', '執行中'
        if any(job['status'] == '清理失敗' for job in self.run_jobs):
            tone, icon, state = 'error', 'error', '清理未確認'
            detail = '仍保留程序控制，請重試停止 · ' + metrics['elapsed']
        elif self.lifecycle == Lifecycle.STOPPING:
            tone, icon, state = 'warning', 'refresh', '停止中'
            detail = '正在確認子程序退出 · ' + metrics['elapsed']
        elif self.ended is not None:
            detail = f'{self.active_strategy_text()} · 耗時 {metrics["elapsed"]}'
            if metrics['failed']:
                tone, icon, state = 'error', 'error', '部分失敗'
            elif self.batch_stopped:
                tone, icon, state = 'warning', 'stop', '已停止'
            elif any(j.get('archive_error') for j in self.run_jobs):
                tone, icon, state = 'warning', 'warning', '清理需確認'
            elif metrics['warnings']:
                tone, icon, state = 'warning', 'warning', '完成含警告'
            else:
                tone, icon, state = 'success', 'check', '全部完成'
        alert = None
        if metrics['failed'] and metrics['warnings']:
            alert = (f'失敗 {metrics["failed"]} 本 · 需檢查 {metrics["warnings"]} 本', 'error')
        elif metrics['failed']:
            alert = (f'失敗 {metrics["failed"]} 本', 'error')
        elif metrics['warnings']:
            alert = (f'需檢查 {metrics["warnings"]} 本（{metrics["warning_pages"]} 頁）', 'warning')
        semantic_detail = f'{alert[0]} · {detail}' if alert else detail
        text = (self.completion_text if self.ended is not None else
                f'{self.lifecycle.name} {state}    {numbers}    {semantic_detail}')
        self.present_summary(text, tone, icon, state, detail, numbers, alert=alert)

    def present_summary(self, text, tone, icon, state, detail, numbers, alert=None):
        self.stats.present(text, tone, icon, state, detail, numbers, alert=alert)
        set_tone(self.overall, tone)
        self.sync_taskbar_progress()

    def sync_taskbar_progress(self):
        taskbar = getattr(self, 'taskbar', None)
        if taskbar is None:
            return
        hwnd = int(self.winId()) if self.isVisible() else 0
        if self.lifecycle in (Lifecycle.PREFLIGHT, Lifecycle.ARCHIVING):
            taskbar.update(hwnd, 'indeterminate', 0, 100)
            return
        if self.lifecycle in (Lifecycle.RUNNING, Lifecycle.STOPPING) and self.run_jobs and self.started:
            metrics = self.batch_metrics()
            done, total = metrics['pages_done'], metrics['pages_total']
            if any(job['status'] == '清理失敗' for job in self.run_jobs):
                taskbar.update(hwnd, 'error', max(1, done), max(1, total))
            elif self.lifecycle == Lifecycle.STOPPING:
                taskbar.update(hwnd, 'paused', done, max(1, total))
            elif total <= 0:
                taskbar.update(hwnd, 'indeterminate', 0, 100)
            else:
                state = 'error' if metrics['failed'] else 'normal'
                taskbar.update(hwnd, state, done, total)
            return
        taskbar.clear(hwnd)

    def reset_summary(self):
        if hasattr(self, 'completion_box'):
            self.completion_box.close()
            self.completion_box.deleteLater()
            del self.completion_box
        self.run_jobs = ()
        self.started = 0.0
        self.ended = None
        self.batch_stopped = False
        self.archive_attempted = False
        self.archive_summary = ''
        self.archive_counts = None
        self.stats.setStyleSheet('')
        self.overall.setRange(0, 100)
        self.overall.setValue(0)
        self.overall.setFormat('等待開始')

    def clear_tasks(self):
        if not self.can_edit_jobs():
            return
        self.reset_summary()
        self.jobs.clear()
        self.table.setRowCount(0)
        self.log.clear()
        self.log_error_badge.hide()
        self.log_warn_badge.hide()
        self.search.clear()
        self.active_filter = 'all'
        self.filter_buttons['all'].setChecked(True)
        self.scanned_root = None
        self.stats.setText('任務已清空')
        self.update_empty_overlay()
        self.transition(Lifecycle.IDLE)

    def toggle_log(self, visible):
        self.log.setVisible(visible)
        self.log_errors_only.setVisible(visible)
        if not visible:
            self.log_error_badge.hide()
            self.log_warn_badge.hide()
        if visible:
            available = max(1, self.content_splitter.height())
            log_height = min(220, max(100, available // 3))
            self.content_splitter.setSizes([max(1, available - log_height), log_height])
            if self.table.currentRow() < 0 and self.jobs:
                self.table.selectRow(0)
            self.show_log()
        else:
            self.content_splitter.setSizes([self.content_splitter.height(), 0])

    def eventFilter(self, watched, event):
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self.empty_overlay.setGeometry(self.table.viewport().rect())
        if (isinstance(watched, QWidget) and watched.window() is self
                and event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress)):
            point = self.mapFromGlobal(event.globalPosition().toPoint())
            edges = Qt.Edge(0)
            if not self.isMaximized() and not self.isFullScreen():
                if point.x() < 7:
                    edges |= Qt.Edge.LeftEdge
                elif point.x() >= self.width() - 7:
                    edges |= Qt.Edge.RightEdge
                if point.y() < 7:
                    edges |= Qt.Edge.TopEdge
                elif point.y() >= self.height() - 7:
                    edges |= Qt.Edge.BottomEdge
            if edges:
                horizontal = bool(edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge))
                vertical = bool(edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge))
                if horizontal and vertical:
                    cursor = (Qt.CursorShape.SizeFDiagCursor if edges in (
                        Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge
                    ) else Qt.CursorShape.SizeBDiagCursor)
                else:
                    cursor = Qt.CursorShape.SizeHorCursor if horizontal else Qt.CursorShape.SizeVerCursor
                watched.setCursor(cursor)
                if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                    if self.windowHandle():
                        self.windowHandle().startSystemResize(edges)
                        return True
            else:
                watched.unsetCursor()
        return super().eventFilter(watched, event)

    def set_status_filter(self, key):
        self.active_filter = key
        self.filter_books()

    def matches_status_filter(self, job):
        mode = self.active_filter
        if mode == 'all':
            return True
        status = job['status']
        if mode == 'running':
            return status == '執行中' and not job.get('lane_waiting')
        if mode == 'attention':
            return (status in ('失敗', '異常退出', '清理失敗', '停滯逾時', '總時間逾時', '已停止')
                    or bool(job.get('archive_error'))
                    or bool((job.get('lane_event') or {}).get('warnings')))
        if mode == 'pending':
            return status != '已完成'
        if mode == 'done':
            return status == '已完成'
        return True

    def filter_books(self):
        query = self.search.text().strip().casefold()
        for row, job in enumerate(self.jobs):
            hidden = (query not in job['book'].name.casefold()) or not self.matches_status_filter(job)
            self.table.setRowHidden(row, hidden)
        self.update_empty_overlay()

    def reset_view_filters(self):
        self.search.clear()
        self.filter_buttons['all'].setChecked(True)
        self.set_status_filter('all')

    def update_empty_overlay(self):
        row_count = self.table.rowCount()
        has_visible = any(not self.table.isRowHidden(row) for row in range(row_count))
        if has_visible:
            self.empty_overlay.hide()
            return
        self.empty_overlay.setGeometry(self.table.viewport().rect())
        if row_count == 0:
            self.empty_icon.setPixmap(action_icon('folder', THEME['info']).pixmap(QSize(34, 34), self.devicePixelRatioF()))
            self.empty_title.setText('拖放書庫資料夾到此處')
            self.empty_subtitle.setText('或點選上方「選擇書庫」／「掃描書庫」以載入漫畫目錄')
            self.empty_reset_button.hide()
        else:
            self.empty_icon.setPixmap(action_icon('search', THEME['warning']).pixmap(QSize(34, 34), self.devicePixelRatioF()))
            self.empty_title.setText('沒有符合目前搜尋或篩選條件的書籍')
            self.empty_subtitle.setText('可清除關鍵字或切回「全部」以檢視所有項目')
            self.empty_reset_button.show()
        self.empty_overlay.show()
        self.empty_overlay.raise_()

    @staticmethod
    def _dropped_directory(mime_data):
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.is_dir():
                    return path
        return None

    def dragEnterEvent(self, event):
        if self.can_edit_jobs() and self._dropped_directory(event.mimeData()) is not None:
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event):
        if not self.can_edit_jobs():
            event.ignore()
            return
        folder = self._dropped_directory(event.mimeData())
        if folder is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.root.setText(str(folder))
        self.scan()

    def _on_backend_chip_clicked(self):
        if self.can_edit_jobs() and self.backend_worker is None and self.queued_check is None:
            self.check_backend()

    def apply_selection(self, mode):
        if not self.can_edit_jobs():
            return
        self.table.blockSignals(True)
        try:
            for row, job in enumerate(self.jobs):
                if self.table.isRowHidden(row):
                    continue
                item = self.table.item(row, 0)
                if item is None:
                    continue
                if mode == 'all':
                    state = Qt.CheckState.Checked
                elif mode == 'none':
                    state = Qt.CheckState.Unchecked
                else:
                    state = Qt.CheckState.Checked if job['status'] != '已完成' else Qt.CheckState.Unchecked
                if job.get('archive_protected'):
                    state = Qt.CheckState.Unchecked
                if item.checkState() != state:
                    item.setCheckState(state)
        finally:
            self.table.blockSignals(False)
        self.update_summary()

    def config_identity(self):
        config = Path(self.config.text()).expanduser().resolve()
        try:
            content = config.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
        except OSError as exc:
            content, digest = b'', str(exc)
        endpoint = batch.resolve_sakura_api_base()
        return (str(config), digest, endpoint), config, content, endpoint

    def new_check(self, identity_data):
        identity, config, content, endpoint = identity_data
        self.backend_generation += 1
        request = BackendRequest(self.backend_generation, identity, config, endpoint, content)
        self.queued_check = request
        return request

    def cancel_pending_start(self):
        self.pending_start = False
        self.pending_identity = None
        self.pending_selection = None
        if self.lifecycle == Lifecycle.PREFLIGHT:
            self.transition(Lifecycle.FINISHED if self.ended is not None else Lifecycle.IDLE)

    def config_changed(self):
        if self.closing:
            return
        self.cancel_pending_start()
        self.backend_ok = False
        self.backend_identity = None
        self.new_check(self.config_identity())
        self.backend_status.setText('設定已變更，等待重新檢查…')
        self.backend_status.setStyleSheet('color:#b8c8dd;border:0;padding:0;')
        self.backend_chip.set_tone('warning')
        if self.backend_worker is None and not self.has_owned_processes():
            self.check_delay.start()
        self.sync_ui()

    def check_backend(self, launch=False):
        if self.closing or self.lifecycle in (Lifecycle.RUNNING, Lifecycle.STOPPING) or self.has_owned_processes():
            return
        data = self.config_identity()
        identity = data[0]
        if launch:
            if self.pending_start:
                return  # Repeated Start is the same intent, never another batch.
            self.pending_start = True
            self.pending_identity = identity
            self.pending_selection = tuple(self.jobs[row] for row in range(len(self.jobs))
                                           if self.table.item(row, 0).checkState() == Qt.CheckState.Checked)
            self.transition(Lifecycle.PREFLIGHT)
        request = self.queued_check
        if request is None or request.identity != identity:
            current = self.backend_request
            if (self.backend_worker is not None and current is not None
                    and current.generation == self.backend_generation and current.identity == identity):
                self.sync_ui()
                return  # An explicit Start can attach to this in-flight check.
            request = self.new_check(data)
        self.check_delay.stop()
        self.backend_ok = False
        self.backend_identity = None
        self.backend_status.setText('正在連接翻譯後端…')
        self.backend_status.setStyleSheet('color:#b8c8dd;border:0;padding:0;')
        self.backend_chip.set_tone('warning')
        if self.backend_worker is None:
            self.queued_check = None
            self.backend_request = request
            self.backend_reply = None
            worker = BackendCheck(request, self)
            self.backend_worker = worker
            worker.result.connect(lambda ok, message, models, r=request:
                                  self.backend_result(r, ok, message, models))
            worker.finished.connect(lambda r=request, w=worker: self.backend_finished(r, w))
            worker.start()
        self.sync_ui()

    def applicable_check(self, request):
        return (not self.closing and request is self.backend_request
                and request.generation == self.backend_generation
                and request.identity == self.config_identity()[0]
                and self.lifecycle not in (Lifecycle.RUNNING, Lifecycle.STOPPING)
                and not self.has_owned_processes())

    def backend_result(self, request, ok, message, models=''):
        if not self.applicable_check(request):
            return
        self.backend_reply = (ok, message, models)

    def display_backend_result(self, ok, message, models):
        self.backend_ok = ok
        self.retry_backend.setVisible(not ok)
        summary = ('已連線  |  模型：' + (models or '未取得模型資訊')) if ok else '後端離線  |  模型：不可用'
        self.backend_status.setText(summary if len(summary) <= 110 else summary[:107] + '…')
        self.backend_status.setToolTip(summary + '\n' + message +
                                       '\n連線成功只代表服務可達，不保證模型能正常完成翻譯。'
                                       '\n模型名稱為後端回報的可用模型，不代表已完成推論驗證。'
                                       '\n閒置時點擊此處可重新檢查後端連線。')
        self.backend_status.setStyleSheet(
            'border:0;padding:0;color:' + ('#86dfac;' if ok else '#ff8e97;'))
        self.backend_chip.set_tone('success' if ok else 'error')
    def backend_finished(self, request, worker):
        if self.backend_worker is not worker:
            return
        self.backend_worker = None
        worker.deleteLater()
        if self.closing:
            QTimer.singleShot(0, self.close)
            return
        if request.identity != self.config_identity()[0] and request.generation == self.backend_generation:
            self.config_changed()  # Same-path edits or endpoint changes without a textChanged signal.
        if self.queued_check is not None:
            self.check_backend()
            return
        if not self.applicable_check(request):
            self.sync_ui()
            return
        # A thread finishing without a result is not success. Fail closed rather
        # than reusing a previous reply; covered by the missing-reply regression.
        ok, message, models = self.backend_reply or (False, '後端檢查未回傳結果', '')
        self.backend_identity = request.identity
        self.display_backend_result(ok, message, models)
        launch = self.pending_start and self.pending_identity == request.identity
        if launch and ok:
            self.begin_translation(approved=request)
        else:
            self.cancel_pending_start()
            if launch:
                QMessageBox.warning(self, '無法開始翻譯', message + '\n\n請啟動後端服務後按「重新檢查」。')
        self.sync_ui()

    def pause_follow(self):
        self.follow = False

    def focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def clear_search_shortcut(self):
        if self.search.text() or self.active_filter != 'all':
            self.search.clear()
            self.filter_buttons['all'].setChecked(True)
            self.set_status_filter('all')

    def rescan_shortcut(self):
        if self.can_edit_jobs() and self.root.text().strip():
            self.scan()

    def locate_running(self):
        target = next((row for row, job in enumerate(self.jobs)
                       if job['status'] == '執行中' and not job.get('lane_waiting')), None)
        if target is None:
            target = next((row for row, job in enumerate(self.jobs) if job['status'] == '執行中'), None)
        if target is None:
            return
        if self.table.isRowHidden(target):
            self.search.clear()
            self.filter_buttons['all'].setChecked(True)
            self.set_status_filter('all')
        self.table.selectRow(target)
        self.table.scrollToItem(self.table.item(target, 0), QAbstractItemView.ScrollHint.PositionAtCenter)

    def preferences(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('介面偏好')
        layout = QVBoxLayout(dialog)
        follow = QCheckBox('跟隨新開始的書籍（手動拖曳捲軸會暫停）')
        follow.setChecked(self.follow)
        layout.addWidget(follow)
        auto_scan = QCheckBox('開啟時自動掃描上次書庫')
        auto_scan.setChecked(self.auto_scan)
        notify = QCheckBox('批次結束時提示音並提醒視窗')
        notify.setChecked(self.notify)
        log_follow = QCheckBox('日誌停在底部時跟隨新訊息')
        log_follow.setChecked(self.log_follow)
        for widget in (auto_scan, notify, log_follow):
            layout.addWidget(widget)
        layout.addWidget(QLabel('開啟時載入上次書庫；不會自動開始翻譯。\n日誌在底部時自動跟隨，往上捲動時保留位置。'))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('確定')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        decorate_buttons(dialog)
        if dialog.exec():
            self.follow = follow.isChecked()
            self.auto_scan = auto_scan.isChecked()
            self.notify = notify.isChecked()
            self.log_follow = log_follow.isChecked()
            for key in ('follow', 'auto_scan', 'notify', 'log_follow'):
                self.settings.setValue(key, getattr(self, key))

    def batch_settings_snapshot(self):
        return dict(self.advanced, concurrency=self.concurrent.value(), batch_size=self.batch_size.value(),
                    stall_timeout=self.stall.value(), force=self.force.isChecked())

    def default_batch_settings(self):
        return {key: self.defaults[key] for key in (*BATCH_RANGES, *BATCH_FLAGS)}

    def apply_batch_settings(self, draft):
        # The nested dialog event loop can process lifecycle changes. Recheck
        # ownership at commit time, not only when the dialog was opened.
        if not self.can_edit_jobs():
            return
        for key, (minimum, maximum) in BATCH_RANGES.items():
            if type(draft[key]) is not int or not minimum <= draft[key] <= maximum:
                raise ValueError(f'{key} must be between {minimum} and {maximum}')
        if any(type(draft[key]) is not bool for key in BATCH_FLAGS):
            raise ValueError('Batch flags must be boolean')
        self.advanced = {key: draft[key] for key in self.advanced}
        self.concurrent.setValue(draft['concurrency'])
        self.batch_size.setValue(draft['batch_size'])
        self.stall.setValue(draft['stall_timeout'])
        self.force.setChecked(draft['force'])

    def batch_settings(self):
        if not self.can_edit_jobs():
            return
        draft = self.batch_settings_snapshot()
        dialog = QDialog(self)
        dialog.setObjectName('batch_settings_dialog')
        dialog.setWindowTitle('批次設定')
        dialog.setMinimumWidth(520)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(10)
        intro = QLabel('常用設定保留於主畫面；滑鼠懸停欄位可查看詳細說明。')
        intro.setObjectName('settingsHint')
        layout.addWidget(intro)
        widgets = {}
        def make_spin(key, tip):
            widget = SpinBox()
            widget.setObjectName(key)
            widget.setRange(*BATCH_RANGES[key])
            widget.setValue(draft[key])
            widget.setMinimumWidth(130)
            widget.setToolTip(tip)
            widgets[key] = widget
            return widget

        def add_group(title, spin_rows, checks=()):
            group = QGroupBox(title)
            group_layout = QVBoxLayout(group)
            group_layout.setSpacing(6)
            form = QFormLayout()
            form.setHorizontalSpacing(14)
            form.setVerticalSpacing(6)
            for key, label, tip in spin_rows:
                lbl = QLabel(label)
                lbl.setMinimumWidth(175)
                lbl.setToolTip(tip)
                form.addRow(lbl, make_spin(key, tip))
            group_layout.addLayout(form)
            for key, label, tip in checks:
                cb = QCheckBox(label)
                cb.setObjectName(key)
                cb.setChecked(draft[key])
                cb.setToolTip(tip)
                widgets[key] = cb
                group_layout.addWidget(cb)
            layout.addWidget(group)
            return group_layout

        lane_layout = add_group(
            '效能與並行 Lane',
            (
                ('lane_books', '持久 Lane 每程序本數', '0 關閉＝每本獨立程序；啟用時自動略過子程序模式'),
                ('lane_slots', '持久 Lane 每程序並行書數', '0＝自動（≤3本 3×1、4–5本 2×2、≥6本 3×2）；1＝單書序列'),
            ),
            (
                ('intra_book_concurrent', '書內並行（多頁管線並行處理）', '同一本書內同時推進偵測／OCR／翻譯／修復階段'),
                ('use_subprocess', '子程序模式（僅持久 Lane 關閉時生效）', '每本／每批獨立子程序；開啟持久 Lane 時會自動略過'),
            ),
        )
        subprocess_hint = QLabel('提示：目前持久 Lane 已啟用，子程序模式將自動略過。')
        subprocess_hint.setObjectName('settingsHint')
        subprocess_hint.setWordWrap(True)
        lane_layout.addWidget(subprocess_hint)

        def sync_subprocess_hint():
            subprocess_hint.setVisible(widgets['lane_books'].value() > 0)

        widgets['lane_books'].valueChanged.connect(lambda _v: sync_subprocess_hint())
        sync_subprocess_hint()

        add_group(
            '穩定度與記憶體保護',
            (
                ('attempts', '重試次數', '-1 表示無限重試'),
                ('timeout', '單本總逾時（秒）', '0 關閉單本總逾時限制'),
                ('memory_limit', '固定記憶體限制（MB）', '0 關閉固定記憶體上限'),
                ('memory_percent', '記憶體比例限制（%）', '0 關閉系統記憶體比例上限'),
                ('batch_per_restart', '每隔幾批重啟', '0 關閉定期重啟'),
            ),
        )

        add_group(
            '圖片與輸出',
            (
                ('max_image_height', '最大圖片高度（像素）', '超過高度時等比例縮小；0 保持原尺寸'),
            ),
            (
                ('force', '覆寫既有輸出（關閉時跳過已存在的圖片）', '勾選後強制重新翻譯所有頁面'),
            ),
        )

        reset = QPushButton('還原 GUI 預設（包含主畫面參數）')
        reset.setObjectName('reset_batch_defaults')
        layout.addWidget(reset)

        def reset_values():
            draft.update(self.default_batch_settings())
            for key, widget in widgets.items():
                if isinstance(widget, QCheckBox):
                    widget.setChecked(draft[key])
                else:
                    widget.setValue(draft[key])
            sync_subprocess_hint()

        reset.clicked.connect(reset_values)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('確定')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        decorate_buttons(dialog)
        if dialog.exec():
            draft.update({key: widget.isChecked() if isinstance(widget, QCheckBox) else widget.value()
                          for key, widget in widgets.items()})
            self.apply_batch_settings(draft)

    @staticmethod
    def spin(row, label, minimum, maximum, value):
        row.addWidget(QLabel(label))
        widget = SpinBox()
        widget.setRange(minimum, maximum)
        widget.setValue(value)
        row.addWidget(widget)
        return widget

    def choose_root(self):
        if not self.can_edit_jobs():
            return
        path = QFileDialog.getExistingDirectory(self, '選擇含書籍子資料夾的書庫', self.root.text())
        if path:
            self.root.setText(path)
            self.scan()

    def choose_config(self):
        if not self.can_edit_jobs():
            return
        path, _ = QFileDialog.getOpenFileName(self, '選擇設定檔', self.config.text(), 'JSON (*.json)')
        if path:
            self.config.setText(path)

    def scan(self):
        if not self.can_edit_jobs():
            return
        try:
            if not self.root.text().strip():
                return
            books = batch.discover_book_dirs(Path(self.root.text()).expanduser())
            config = batch.load_config_dict(Path(self.config.text()))
            output_format = (config.get('cli') or {}).get('format')
            self.reset_summary()
            self.jobs = []
            self.table.setRowCount(0)
            for book in books:
                total = batch.count_source_images(book)
                protected = has_archive_record(book)
                archive_error = None
                if protected:
                    try:
                        outputs = archived_outputs(book)
                        total = done = len(outputs)
                    except (OSError, ValueError) as exc:
                        outputs, done, archive_error = (), 0, str(exc)
                else:
                    outputs = expected_outputs(book, output_format)
                    try:
                        retry = retry_outputs(book, outputs)
                        done, _ = validate_outputs(p for p in outputs if p not in retry)
                    except (OSError, ValueError) as exc:
                        protected, done, archive_error = True, 0, str(exc)
                row = self.table.rowCount()
                self.table.insertRow(row)
                for col, text in ((0, book.name), (1, '待處理'), (3, '--:--')):
                    self.table.setItem(row, col, QTableWidgetItem(text))
                self.table.item(row, 0).setCheckState(Qt.CheckState.Checked if done < total and not protected else Qt.CheckState.Unchecked)
                self.table.item(row, 0).setToolTip(book.name + '\n' + str(book))
                self.table.item(row, 0).setIcon(action_icon('book'))
                status = '已完成' if done >= total else ('部分完成' if done else '待處理')
                if archive_error:
                    status = '清理失敗'
                self.table.item(row, 1).setText(status)
                self.table.setItem(row, 2, QTableWidgetItem(f'{done} / {total}'))
                self.table.item(row, 2).setData(PROGRESS_ROLE, (done, total, status))
                self.table.item(row, 3).setFont(QFont('Consolas', 10))
                self.table.item(row, 3).setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setRowHeight(row, ROW_HEIGHT)
                self.jobs.append(dict(book=book, total=total, done=done, status=status,
                                      process=None, start=None, end=None, last=time.monotonic(),
                                      complete=None, tail='', decoder=None, path=None, file=None,
                                      outputs=outputs, guard=None, cleanup=None, exit_code=None,
                                      stop_reason=None, error=archive_error, archive_protected=protected,
                                      archived=protected and not archive_error, archive_error=archive_error))
                self.render_job_row(row, self.jobs[-1])
            self.stats.setText(f'READY    {len(books)} 本書籍  /  {sum(j["total"] for j in self.jobs)} 頁')
            self.settings.setValue('root', self.root.text())
            self.scanned_root = Path(self.root.text()).expanduser().resolve()
            self.filter_books()
            self.transition(Lifecycle.IDLE)
        except Exception as exc:
            QMessageBox.warning(self, '無法掃描書庫', str(exc))

    def start(self):
        if not self.can_edit_jobs():
            return
        if not self.jobs or self.scanned_root != Path(self.root.text()).expanduser().resolve():
            self.scan()
        if not any(self.table.item(row, 0).checkState() == Qt.CheckState.Checked
                   for row in range(len(self.jobs))):
            QMessageBox.information(self, '尚未選擇書籍', '請先勾選要翻譯的書籍。')
            return
        self.check_backend(launch=True)

    def reset_job(self, job, outputs, selected, retry=frozenset()):
        if job.get('process') is not None or job.get('guard') is not None or job.get('cleanup') is not None:
            raise RuntimeError('Cannot reset an owned/unverified process')
        valid, _ = validate_outputs(p for p in outputs if p not in retry)
        job['retry_outputs'] = retry
        job['completed_at_start'] = False
        if selected and not job.get('archive_protected'):
            job['archive_error'] = None
        job.pop('retry_baseline', None)
        job.update(outputs=outputs, total=len(outputs), selected=selected, initial_valid=valid,
                   initial_snapshot=output_snapshot(outputs), available=valid, done=valid,
                   start=None, end=None, complete=None, exit_code=None, exit_status=None,
                   stop_reason=None, error=None, tail='', decoder=None, path=None, file=None,
                   baseline={}, snapshot={}, exit_seen=False, finalized=False,
                   lane=None, lane_event=None, lane_waiting=False, lane_retries=0, event_buf='',
                   lane_exit=None, memory_requeues=0,
                   run_id=self.run_generation, status='待處理' if selected else '未選取')
        if selected and self.options.force:
            job['done'] = 0
        elif selected and valid == len(outputs):
            job['completed_at_start'] = True
            job['status'] = '已完成'
        if job.get('archive_protected'):
            job['status'] = '已完成' if job.get('archived') else '清理失敗'

    def begin_translation(self, approved=None):
        # Internal entry used by synthetic P0 tests. GUI Start enters through the
        # request-identified PREFLIGHT path; never reset a live/uncleaned job.
        if self.closing or self.has_owned_processes() or self.lifecycle in (Lifecycle.RUNNING, Lifecycle.STOPPING):
            return
        if self.lifecycle == Lifecycle.PREFLIGHT and (
                approved is None or not self.applicable_check(approved) or not self.pending_start):
            return
        if self.scanned_root != Path(self.root.text()).expanduser().resolve():
            if self.lifecycle == Lifecycle.PREFLIGHT:
                self.cancel_pending_start()
                return
            self.scan()
        if not self.jobs:
            self.scan()
        if not self.jobs:
            return
        selected = (self.pending_selection if self.lifecycle == Lifecycle.PREFLIGHT else
                    tuple(self.jobs[row] for row in range(len(self.jobs))
                          if self.table.item(row, 0).checkState() == Qt.CheckState.Checked))
        selected = tuple(job for job in selected if not job.get('archive_protected'))
        if not selected:
            QMessageBox.information(self, '尚未選擇書籍', '請先勾選要翻譯的書籍。')
            self.cancel_pending_start()
            return
        selected_ids = {id(job) for job in selected}
        try:
            batch.load_config_dict(Path(self.config.text()))
            if not Path(self.config.text()).is_file():
                raise ValueError('設定檔不存在')
            output_format = (batch.load_config_dict(Path(self.config.text())).get('cli') or {}).get('format')
            output_sets = [job['outputs'] if job.get('archive_protected') else expected_outputs(job['book'], output_format)
                           for job in self.jobs]
            retries = [retry_outputs(job['book'], outputs) if id(job) in selected_ids else set()
                       for job, outputs in zip(self.jobs, output_sets)]
        except Exception as exc:
            QMessageBox.warning(self, '設定檔錯誤', str(exc))
            self.cancel_pending_start()
            return
        self.settings.setValue('config', self.config.text())
        self.options = batch.BatchOptions(
            config=Path(self.config.text()).resolve(), force=self.force.isChecked(),
            use_gpu=False, batch_size=self.batch_size.value(),
            **{key: value for key, value in self.advanced.items() if key not in ('timeout', 'lane_books', 'lane_slots')},
        )
        self.reset_summary()
        self.run_generation += 1
        self.started = time.monotonic()
        self.ended = None
        self.batch_stopped = False
        self.run_cleanup_enabled = self.cleanup_outputs.isChecked()
        self.lane_memory_streak = 0
        self.memory_wait_since = None
        self.lanes_launched = 0
        self.stats.setStyleSheet('')
        for job, outputs, retry in zip(self.jobs, output_sets, retries):
            self.reset_job(job, outputs, id(job) in selected_ids, retry)
        self.run_jobs = tuple(job for job in self.jobs if job['selected'])
        initial_pending = sum(1 for job in self.run_jobs if job['status'] == '待處理')
        self.run_process_limit, self.run_lane_slots = self.resolve_lane_plan(initial_pending)
        self.pending_start = False
        self.pending_selection = None
        self.pending_identity = None
        self.log.clear()
        self.transition(Lifecycle.RUNNING)
        self.schedule()

    def pending_jobs(self):
        # Keep table order stable; dispatch books with the most remaining pages first.
        return sorted((job for job in self.jobs if job['status'] == '待處理'),
                      key=lambda job: max(0, job['total'] - job['done']), reverse=True)

    def resolve_lane_plan(self, initial_pending: int) -> tuple[int, int]:
        """Choose (process_limit, lane_slots) once per batch run.

        lane_slots == 0 (auto 3-tier):
        - <= 3 pending books: isolated single-slot processes up to concurrency (3x1)
        - 4-5 pending books: 2x2 shared-model lanes (4 slots, 2 model copies)
        - >= 6 pending books: 3x2 shared-model lanes when concurrency >= 3 (6 slots, 3 model copies)
        """
        concurrency = self.concurrent.value()
        lane_books = self.advanced.get('lane_books', 0)
        configured_slots = int(self.advanced.get('lane_slots', 0) or 0)
        if not lane_books:
            return concurrency, 1
        if configured_slots > 0:
            return concurrency, configured_slots
        if concurrency >= 3 and initial_pending >= 6:
            return min(concurrency, 3), 2
        if concurrency >= 2 and initial_pending >= 4:
            return min(concurrency, 2), 2
        return concurrency, 1

    def warm_lane_tail_capacity(self, lane_books):
        """Return spare book slots on active dynamic lanes nearly done with their current book."""
        process_limit = getattr(self, 'run_process_limit', None) or self.concurrent.value()
        if not lane_books or process_limit <= 1:
            return 0
        seen = set()
        capacity = 0
        for job in self.jobs:
            lane = job.get('lane')
            if not lane or job['process'] is None or id(lane) in seen:
                continue
            seen.add(id(lane))
            leader = lane[0]
            if not leader.get('dynamic_lane') or leader.get('exit_seen') or leader.get('cleanup') is not None:
                continue
            spare = lane_books - len(lane)
            if spare <= 0:
                continue
            active_members = [m for m in lane if m.get('lane_event') is None]
            if not active_members:
                continue
            if any(max(0, current['total'] - current['done']) <= LANE_TAIL_WARM_PAGES
                   for current in active_members):
                capacity += spare
        return capacity

    def waiting_for_memory(self):
        if self.memory_wait_since is None:
            return False
        import psutil
        limit = self.options.memory_percent
        if psutil.virtual_memory().percent <= limit:
            self.memory_wait_since = None
            return False
        if time.monotonic() - self.memory_wait_since >= 60:
            self.batch_stopped = True
            self.memory_wait_since = None
            for job in self.jobs:
                if job['status'] == '待處理':
                    job.update(status='已停止', error=f'RAM 持續超過 {limit}% 達 60 秒')
        return True

    def schedule(self):
        if self.lifecycle != Lifecycle.RUNNING:
            return
        active = len({id(j['process']) for j in self.jobs if j['process'] is not None})
        lane_books = self.advanced.get('lane_books', 0)
        process_limit = self.run_process_limit or self.concurrent.value()
        lane_slots = (self.run_lane_slots or max(1, int(self.advanced.get('lane_slots', 1) or 1))) if lane_books else 1
        pending_list = self.pending_jobs()
        if pending_list and self.waiting_for_memory():
            return
        for idx, job in enumerate(pending_list):
            if active >= process_limit:
                break
            if job['status'] != '待處理':
                continue
            remaining_pending = sum(1 for j in pending_list[idx:] if j['status'] == '待處理')
            if (active > 0 and getattr(self, 'lanes_launched', 0) >= process_limit
                    and remaining_pending <= self.warm_lane_tail_capacity(lane_books)):
                break
            # Persistent lane: one process translates several books (models load once).
            group = [job]
            dynamic_lane = bool(lane_books and (process_limit > 1 or lane_slots > 1))
            if lane_books and dynamic_lane and lane_slots > 1:
                initial_count = min(lane_slots, lane_books)
                group += [j for j in pending_list[idx + 1:] if j['status'] == '待處理'][:initial_count - 1]
            elif lane_books and not dynamic_lane:
                pending = self.pending_jobs()
                slots = process_limit - active
                group_size = min(lane_books, (len(pending) + slots - 1) // slots)
                group += [j for j in pending if j is not job][:group_size - 1]
            logs = batch.PROJECT_ROOT / 'result' / 'batch_logs'
            logs.mkdir(parents=True, exist_ok=True)
            path = batch.make_log_path(logs, self.jobs.index(job) + 1, job['book'].name)
            job['path'] = path.with_name(f'{path.stem}_{self.run_generation}_{uuid.uuid4().hex[:8]}{path.suffix}')
            try:
                job['file'] = job['path'].open('xb')
            except OSError as exc:
                job['status'] = '失敗'
                job['tail'] = str(exc)
                continue
            process = QProcess(self)
            process.setWorkingDirectory(str(batch.PROJECT_ROOT))
            process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            env = QProcessEnvironment.systemEnvironment()
            env.insert('PYTHONUNBUFFERED', '1')
            env.insert('PYTHONIOENCODING', 'utf-8')
            env.insert('MANGA_BATCH_RETRY', '1')
            process.setProcessEnvironment(env)
            command = batch.build_local_command(Path(sys.executable), job['book'], self.options)
            if lane_books:
                at = command.index('-i')
                command[at + 1:at + 2] = [str(j['book']) for j in group]
                # A lane is its own bounded worker; subprocess mode would restart per book/page instead.
                command = [arg for arg in command if arg != '--subprocess'] + ['--book-lane']
                if lane_slots > 1:
                    command.extend(['--book-lane-slots', str(lane_slots)])
                if dynamic_lane:
                    command.append('--book-lane-stdin')
            if os.name == 'nt':
                try:
                    job['guard'] = WindowsJob()
                    command = [sys.executable, str(Path(__file__).with_name('batch_job_runtime.py')),
                               job['guard'].name, *command]
                except Exception as exc:
                    self.job_message(job, f'Cannot contain translator process: {exc}')
                    job['status'] = '失敗'
                    job['file'].close()
                    job['file'] = None
                    process.deleteLater()
                    continue
            now = time.monotonic()
            job['dynamic_lane'] = dynamic_lane
            job['lane_slots'] = lane_slots
            job['lane_stdin_closed'] = False
            for member_idx, member in enumerate(group):
                member['baseline'] = output_snapshot(member['outputs'])
                member['snapshot'] = member['baseline']
                if self.options.force:
                    member['done'] = 0
                member.update(process=process, status='執行中', start=now, last=now,
                              decoder=codecs.getincrementaldecoder('utf-8')('replace'),
                              lane=group if lane_books else None, lane_event=None, event_buf='',
                              lane_exit=None, lane_waiting=member_idx >= lane_slots)
                if member is not job:  # share the leader's log file and job object
                    member.update(path=job['path'], file=job['file'], guard=job.get('guard'))
            token = job['run_id']
            process.readyReadStandardOutput.connect(lambda j=job, p=process, t=token:
                                                    self.drain(j) if self.owns_callback(j, p, t) else None)
            process.finished.connect(lambda code, status, j=job, p=process, t=token:
                                     self.finished(j, code, status, p, t))
            process.errorOccurred.connect(lambda error, j=job, p=process, t=token:
                                          self.process_error(j, error) if self.owns_callback(j, p, t) else None)
            process.start(command[0], command[1:])
            if self.follow:
                self.table.scrollToItem(self.table.item(self.jobs.index(job), 0))
            active += 1
            self.lanes_launched = getattr(self, 'lanes_launched', 0) + 1
        if not any(j['process'] is not None or j['status'] == '待處理' for j in self.jobs):
            self.complete_batch()
        self.sync_ui()

    def owns_callback(self, job, process, token):
        return (job.get('process') is process and job.get('run_id') == token
                and token == self.run_generation and not job.get('finalized'))

    def drain(self, job):
        if job['process'] is None:
            return
        data = bytes(job['process'].readAllStandardOutput())
        if job['file']:
            job['file'].write(data)
            job['file'].flush()
        text = job['decoder'].decode(data)
        job['tail'] = (job['tail'] + text)[-60000:]
        self.lane_events(job, text)

    @staticmethod
    def same_path(a, b):
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))

    def lane_events(self, leader, text):
        """Read book receipts; only lanes may validate completion before process exit."""
        lane = leader.get('lane') or [leader]
        buf = leader['event_buf'] + text
        *lines, leader['event_buf'] = buf.split('\n')
        for line in lines:
            at = line.find(LANE_EVENT_PREFIX)
            if at < 0:
                continue
            try:
                event, _ = json.JSONDecoder().raw_decode(line[at + len(LANE_EVENT_PREFIX):])
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if (event.get('interrupted') == 'memory' or
                    (event.get('event') == 'lane_exit' and event.get('reason') == 'memory')):
                if self.memory_wait_since is None and self.options.memory_percent:
                    self.memory_wait_since = time.monotonic()
            if event.get('event') == 'lane_exit':
                leader['lane_exit'] = event
                continue
            if event.get('event') != 'book_done':
                continue
            matched = False
            for member in lane:
                if member['lane_event'] is None and self.same_path(member['book'], event.get('book', '')):
                    matched = True
                    member['lane_event'] = event
                    member['lane_waiting'] = False
                    if (leader.get('lane') and not event.get('error') and not event.get('failed')
                            and not event.get('interrupted')):
                        done, errors = validate_outputs(
                            member['outputs'], validation_baseline(member, self.options.force))
                        if not errors:
                            member.update(status='已完成', done=done, available=done,
                                          end=time.monotonic(), error=None)
                    break
            if matched and leader.get('dynamic_lane') and not event.get('interrupted'):
                self.advance_lane(leader)
            nxt = next((m for m in lane if m['lane_event'] is None), None)
            if nxt is not None and nxt['lane_waiting']:
                now = time.monotonic()
                nxt.update(lane_waiting=False, start=now, last=now)
        for member in lane[1:]:
            member['tail'] = leader['tail']

    def advance_lane(self, leader):
        """Claim next pending book(s) up to lane_slots as books finish in this worker."""
        if leader.get('lane_stdin_closed'):
            return
        if self.memory_wait_since is not None:
            # Drain current work and release the worker's models before a restart.
            leader['lane_stdin_closed'] = True
            leader['process'].closeWriteChannel()
            return
        lane = leader['lane']
        slots = max(1, int(leader.get('lane_slots', 1) or 1))
        active_in_lane = sum(1 for m in lane if m.get('lane_event') is None)
        while active_in_lane < slots and len(lane) < self.advanced['lane_books']:
            if self.lifecycle != Lifecycle.RUNNING or self.batch_stopped:
                break
            pending = next(iter(self.pending_jobs()), None)
            if pending is None:
                break
            pending['baseline'] = output_snapshot(pending['outputs'])
            pending['snapshot'] = pending['baseline']
            if self.options.force:
                pending['done'] = 0
            now = time.monotonic()
            pending.update(process=leader['process'], status='執行中', start=now, last=now,
                           lane=lane, lane_event=None, lane_exit=None, lane_waiting=False,
                           path=leader['path'], file=leader['file'], guard=leader.get('guard'))
            lane.append(pending)
            leader['process'].write((json.dumps(str(pending['book']), ensure_ascii=False) + '\n').encode('utf-8'))
            active_in_lane += 1
        if (self.lifecycle != Lifecycle.RUNNING or self.batch_stopped
                or len(lane) >= self.advanced['lane_books']
                or next(iter(self.pending_jobs()), None) is None):
            leader['lane_stdin_closed'] = True
            leader['process'].closeWriteChannel()

    def process_error(self, job, error):
        if job['process'] is not None and error == QProcess.ProcessError.FailedToStart:
            job['tail'] += '\n' + job['process'].errorString()
            self.finished(job, -1)

    def job_message(self, job, message):
        text = f'\n[Batch panel] {message}\n'
        job['tail'] = (job['tail'] + text)[-60000:]
        if job.get('file'):
            job['file'].write(text.encode('utf-8'))
            job['file'].flush()

    def finished(self, job, code, exit_status=None, process=None, token=None):
        if (job['process'] is None or job.get('exit_seen') or
                (process is not None and not self.owns_callback(job, process, token))):
            return
        job['exit_seen'] = True
        self.drain(job)
        for member in job.get('lane') or (job,):
            member.update(exit_seen=True, exit_code=code, exit_status=exit_status)
        if job.get('cleanup') is not None:
            return  # Cleanup controller must verify the entire job first.
        process, token = job['process'], job['run_id']
        QTimer.singleShot(250, lambda j=job, p=process, t=token:
                          self.after_exit(j) if self.owns_callback(j, p, t) else None)

    def after_exit(self, job):
        if job['process'] is None or job.get('cleanup') is not None:
            return
        try:
            if job.get('guard') is not None and job['guard'].active_count():
                self.terminate_job(job, '異常退出', 'Parent exited but contained descendants remain')
                return
        except Exception as exc:
            self.terminate_job(job, '異常退出', f'Unable to verify descendants: {exc}')
            return
        self.finalize_job(job)

    def finalize_job(self, job):
        if job['process'] is None or job.get('finalized'):
            return
        if job.get('lane'):
            self.finalize_lane(job['lane'])
            return
        job['done'], errors = validate_outputs(
            job['outputs'], validation_baseline(job, self.options.force))
        if job.get('stop_reason'):
            job['status'] = job['stop_reason']
        elif job.get('exit_code') != 0 or job.get('exit_status') == QProcess.ExitStatus.CrashExit:
            job['status'] = '異常退出' if not errors else '失敗'
        else:
            job['status'] = '失敗' if errors else '已完成'
        job['error'] = '; '.join(errors[:10]) or None
        # Availability and overwrite progress are distinct: unchanged valid old
        # pages can remain available without satisfying P0's current-run proof.
        job['available'] = job['done']
        if self.options.force:
            job['available'], _ = validate_outputs(job['outputs'])
        job['finalized'] = True
        self.job_message(job, f"Result={job['status']}; exit={job.get('exit_code')}; "
                         f"validated={job['done']}/{job['total']}; {job['error'] or ''}")
        job['end'] = time.monotonic()
        if job['file']:
            job['file'].close()
        job['file'] = None
        if job.get('guard') is not None:
            job['guard'].close()
            job['guard'] = None
        job['process'].deleteLater()
        job['process'] = None
        token = self.run_generation
        QTimer.singleShot(0, lambda: self.schedule() if token == self.run_generation else None)
        self.sync_ui()

    def finalize_lane(self, lane):
        """Finalize every book of a lane from its own validated outputs, then release the shared process.

        A lane event is a notification only: a book is complete when its outputs validate.
        Books the lane never reached (crash/stall elsewhere) are requeued once.
        """
        leader = lane[0]
        memory_exit = (leader.get('lane_exit') or {}).get('reason') == 'memory'
        for job in lane:
            job['done'], errors = validate_outputs(
                job['outputs'], validation_baseline(job, self.options.force))
            event = job.get('lane_event') or {}
            ok_event = bool(event) and not event.get('error') and not event.get('failed')
            requeue = False
            if ok_event and not errors:
                job['status'] = '已完成'
            elif job.get('stop_reason') and job['stop_reason'] != LANE_STOP:
                job['status'] = job['stop_reason']
            elif memory_exit and not event and not self.batch_stopped:
                requeue = 'unstarted'  # the lane stopped before this book: no attempt is charged
            elif (memory_exit and event.get('interrupted') and not self.batch_stopped
                  and job['memory_requeues'] < LANE_MEMORY_REQUEUES):
                requeue = 'memory'  # stopped at a page boundary by the RAM limit; saved pages are kept
            elif event:
                job['status'] = '失敗' if errors else '異常退出'
            elif job['lane_retries'] < 1 and not self.batch_stopped:
                requeue = 'crash'
            else:
                job['status'] = '異常退出' if not errors else '失敗'
            job['error'] = '; '.join([*errors[:10], *([event['error']] if event.get('error') else [])]) or None
            job['available'] = job['done']
            if self.options.force:
                job['available'], _ = validate_outputs(job['outputs'])
            self.job_message(job, f"Result={'requeued (' + requeue + ')' if requeue else job['status']}; "
                             f"exit={job.get('exit_code')}; validated={job['done']}/{job['total']}; "
                             f"{job['error'] or ''}")
            job['end'] = job.get('end') or time.monotonic()
            job['requeue'] = requeue
        if leader['file']:
            leader['file'].close()
        if leader.get('guard') is not None:
            leader['guard'].close()
        process = leader['process']
        # Global brake: if the RAM limit keeps stopping lanes before any book completes, new lanes
        # would only hit it again. Stop scheduling instead of cycling processes.
        if any(job['status'] == '已完成' for job in lane):
            self.lane_memory_streak = 0
        if memory_exit:
            self.lane_memory_streak = getattr(self, 'lane_memory_streak', 0) + 1
        brake = memory_exit and self.lane_memory_streak >= LANE_MEMORY_STREAK
        for job in lane:
            requeue = job.pop('requeue')
            job.update(file=None, guard=None, process=None, finalized=True, lane_waiting=False)
            if requeue:
                job.update(status='待處理', lane=None, lane_event=None, lane_exit=None, exit_seen=False,
                           finalized=False, exit_code=None, exit_status=None, stop_reason=None)
                if requeue in ('memory', 'crash'):
                    # A replacement from an earlier lane still counts for this run.
                    job.setdefault('retry_baseline', job['baseline'])
                    job['memory_requeues' if requeue == 'memory' else 'lane_retries'] += 1
        if brake:
            reason = (f'RAM limit stopped {self.lane_memory_streak} lanes in a row with no book completed; '
                      f'scheduling stopped')
            self.batch_stopped = True
            for job in self.jobs:
                if job['status'] == '待處理':
                    job.update(status='已停止', error=reason)
            self.job_message(leader, reason)
        process.deleteLater()
        token = self.run_generation
        QTimer.singleShot(0, lambda: self.schedule() if token == self.run_generation else None)
        self.sync_ui()

    def terminate_job(self, job, status, detail=''):
        if job.get('lane') and job is not job['lane'][0]:
            # The lane shares one process: record this book's reason, stop via the leader.
            job['stop_reason'] = status
            self.job_message(job, f'{status} requested. {detail}')
            leader = job['lane'][0]
            if leader.get('cleanup') is None:
                self.terminate_job(leader, LANE_STOP, detail)
            return
        process = job['process']
        if process is None or job.get('cleanup') is not None:
            return
        job['stop_reason'] = status
        if job['status'] != '已完成':
            job['status'] = '清理中'
        self.job_message(job, f'{status} requested. {detail}')
        cleaner = ProcessCleanup(process, job.get('guard'), self)
        job['cleanup'] = cleaner
        self.cleaners.append(cleaner)
        def cleaned(ok, message):
            self.job_message(job, message)
            job['cleanup'] = None
            self.cleaners.remove(cleaner)
            cleaner.deleteLater()
            if ok:
                self.finalize_job(job)
            else:
                # Retain process/job handles and block rerun/close: not confirmed stopped.
                job['status'] = '清理失敗'
                job['error'] = message
                self.sync_ui()
        cleaner.done.connect(cleaned)
        cleaner.start()
        self.sync_ui()

    def stop(self):
        if self.archive_worker is not None:
            return  # Do not interrupt a destructive promotion/removal transaction.
        if not self.has_owned_processes() and self.lifecycle not in (Lifecycle.RUNNING, Lifecycle.STOPPING):
            return
        self.transition(Lifecycle.STOPPING)
        self.batch_stopped = True
        for job in self.jobs:
            if job['process'] is not None:
                self.terminate_job(job, '已停止')
            elif job['status'] == '待處理':
                job['status'] = '已停止'
        self.sync_ui()

    def complete_batch(self):
        if (self.ended is not None or not self.started or not self.run_jobs
                or self.lifecycle not in (Lifecycle.RUNNING, Lifecycle.STOPPING, Lifecycle.ARCHIVING)
                or self.has_owned_processes() or any(j['status'] == '待處理' for j in self.run_jobs)):
            return
        if self.run_cleanup_enabled and not self.batch_stopped and not self.archive_attempted:
            self.archive_attempted = True
            targets = []
            for index, job in enumerate(self.run_jobs):
                if (job['status'] == '已完成' and not job.get('error') and not job.get('archive_protected')
                        and self.cleanup_receipt_is_safe(job) and not job.get('stop_reason')):
                    reused = {}
                    if job['completed_at_start'] or job['lane_event']['skipped']:
                        reused = {p: sig for p, sig in job['initial_snapshot'].items()
                                  if p not in job['retry_outputs']}
                    targets.append((index, job['book'], tuple(job['outputs']), reused))
            self.archive_skipped = len(self.run_jobs) - len(targets)
            if targets:
                self.archive_progress = f'準備清理 {len(targets)} 本成功作品'
                worker = OutputCleanupWorker(tuple(targets), self)
                self.archive_worker = worker
                worker.progress.connect(self.archive_status)
                generation = self.run_generation
                worker.finished.connect(lambda: self.archive_finished(worker, generation))
                self.transition(Lifecycle.ARCHIVING)
                worker.start()
                return
            self.record_cleanup_counts(0, 0)
        self.ended = time.monotonic()
        metrics = self.batch_metrics()
        completed, failed = metrics['completed'], metrics['failed']
        if failed:
            title, color, background = '批次結束，部分工作失敗', '#ffacb4', '#43232d'
        elif self.batch_stopped:
            title, color, background = '工作已停止', '#ffd08c', '#423321'
        elif any(j.get('archive_error') for j in self.run_jobs):
            title, color, background = '翻譯完成，部分作品清理失敗', '#ffd08c', '#423321'
        elif any((j.get('lane_event') or {}).get('warnings') for j in self.run_jobs):
            title, color, background = '處理完成，部分翻譯需檢查（含原文回退）', '#ffd08c', '#423321'
        else:
            title, color, background = '全部翻譯完成', '#9aefbc', '#173c2b'
        self.completion_text = (f'{title}   |   {completed} / {metrics["books"]} 本完成'
                                f'   |   {failed} 本失敗   |   耗時 {batch.elapsed_text(self.started, self.ended)}'
                                + (f'   |   {self.archive_summary}' if self.archive_summary else ''))
        self.stats.setText(self.completion_text)
        self.transition(Lifecycle.FINISHED)
        if self.notify and not self.batch_stopped:
            self.notify_completion(metrics)
        if self.queued_check is not None:
            self.check_delay.start()

    @staticmethod
    def cleanup_receipt_is_safe(job):
        event = job.get('lane_event')
        if job.get('completed_at_start'):
            # reset_job validated every output and deliberately launched no worker.
            return (event is None and job['start'] is None and not job['retry_outputs']
                    and job['initial_valid'] == job['total'] > 0
                    and len(job['initial_snapshot']) == job['total']
                    and output_snapshot(job['outputs']) == job['initial_snapshot'])
        if not isinstance(event, dict) or event.get('event') != 'book_done':
            return False
        counts = ('success', 'failed', 'skipped', 'total', 'warnings')
        if not (all(type(event.get(key)) is int for key in counts)
                and event['total'] == job['total'] > 0
                and event['failed'] == event['warnings'] == 0
                and event.get('warning_pages') == []
                and event.get('error', True) is None and not event.get('interrupted')):
            return False
        if event['skipped'] == 0:
            return event['success'] == job['total']
        # Ordinary resumes and warning retries may reuse only verified outputs.
        retry = job.get('retry_outputs')
        # A replacement worker may skip every page after the first worker
        # repaired all pending outputs but exited before reporting completion.
        if (retry is None or event['success'] < 0
                or (event['success'] == 0 and 'retry_baseline' not in job)
                or event['skipped'] < job['initial_valid']
                or event['success'] + event['skipped'] != job['total']):
            return False
        reused = {p: sig for p, sig in job['initial_snapshot'].items() if p not in retry}
        if len(reused) != job['initial_valid']:
            return False
        if 'retry_baseline' in job:
            # The final worker also skips pages repaired before the requeue.
            current = output_snapshot(job['baseline'])
            first = job['retry_baseline']
            reused.update({p: sig for p, sig in job['baseline'].items()
                           if p in retry and sig != first.get(p) and current.get(p) == sig})
        return len(reused) == event['skipped'] and output_snapshot(reused) == reused

    def archive_status(self, text):
        self.archive_progress = text
        self.update_summary()

    def archive_finished(self, worker, generation):
        if worker is not self.archive_worker or generation != self.run_generation:
            return
        failures = 0
        for index, outputs, error in worker.results:
            job = self.run_jobs[index]
            if error:
                failures += 1
                job['archive_error'] = error
                try:
                    job['archive_protected'] = has_archive_record(job['book'])
                except OSError:
                    job['archive_protected'] = True
                message = f'成品清理失敗：{error}'
            else:
                job.update(outputs=outputs, archived=True, archive_protected=True, archive_error=None)
                message = '成品清理完成：根目錄僅保留結果圖片與 translation_map.json'
            self.job_message(job, message)
            if job.get('path'):
                try:
                    with job['path'].open('ab') as stream:
                        stream.write(('\n[Batch panel] ' + message + '\n').encode('utf-8'))
                except OSError:
                    pass  # UI retains the outcome even if the log volume is unavailable.
            self.render_job_row(self.jobs.index(job), job)
        self.record_cleanup_counts(len(worker.results) - failures, failures)
        self.archive_worker = None
        worker.deleteLater()
        self.complete_batch()
        self.sync_ui()

    def record_cleanup_counts(self, succeeded, failed):
        self.archive_counts = (succeeded, self.archive_skipped, failed)
        self.archive_summary = (f'清理：成功 {succeeded} 本、跳過 {self.archive_skipped} 本、'
                                f'失敗 {failed} 本')

    def notify_completion(self, metrics):
        QApplication.beep()
        QApplication.alert(self, 5000)
        self.completion_box = CompletionDialog(self, metrics, self.archive_counts)
        self.completion_box.show()

    def batch_metrics(self):
        jobs = self.run_jobs
        failed = {'失敗', '異常退出', '清理失敗', '停滯逾時', '總時間逾時'}
        progress = sum(min(j['done'], j['total']) for j in jobs)
        before = sum(j['initial_valid'] for j in jobs)
        return {
            'books': len(jobs), 'completed': sum(j['status'] == '已完成' for j in jobs),
            'failed': sum(j['status'] in failed for j in jobs),
            'warnings': sum(bool((j.get('lane_event') or {}).get('warnings')) for j in jobs),
            'warning_pages': sum(int((j.get('lane_event') or {}).get('warnings') or 0) for j in jobs),
            'running': sum(j['process'] is not None and not j.get('lane_waiting')
                           and not j.get('lane_event') for j in jobs),
            'stopped': sum(j['status'] == '已停止' for j in jobs),
            'pages_total': sum(j['total'] for j in jobs), 'pages_done': progress,
            'pages_before': before, 'pages_available': sum(j['available'] for j in jobs),
            'pages_added': sum(max(0, j['done'] - j['initial_valid']) for j in jobs) if not self.options.force else 0,
            'pages_updated': progress if self.options.force else 0,
            'elapsed': batch.elapsed_text(self.started, self.ended) if self.started else '--:--',
        }

    def tick(self):
        now = time.monotonic()
        if self.lifecycle == Lifecycle.RUNNING and self.memory_wait_since is not None:
            self.schedule()
        for row, job in enumerate(self.jobs):
            if job['process'] is not None and job['status'] == '執行中':
                snapshot = output_snapshot(job['outputs'])
                if snapshot != job.get('snapshot'):
                    job['last'] = now
                job['snapshot'] = snapshot
                job['available'] = len(snapshot)
                baseline = validation_baseline(job, self.options.force)
                done = sum(signature != baseline.get(path) for path, signature in snapshot.items())
                job['done'] = done
                if job.get('lane_waiting') or job.get('lane_event'):
                    pass  # not started yet / already reported: the lane's current book carries the clocks
                elif self.advanced['timeout'] and now - job['start'] >= self.advanced['timeout']:
                    self.terminate_job(job, '總時間逾時')
                elif self.stall.value() and now - job['last'] >= self.stall.value():
                    self.terminate_job(job, '停滯逾時')
            self.render_job_row(row, job)
        if self.active_filter != 'all':
            self.filter_books()
        self.complete_batch()
        self.sync_ui()
        if self.run_jobs and self.started:
            metrics = self.batch_metrics()
            done, pages, total = metrics['completed'], metrics['pages_done'], metrics['pages_total']
            self.overall.setRange(0, total)
            self.overall.setValue(pages)
            pct = int(round(pages * 100 / total)) if total else 0
            self.overall.setFormat(f'{pages} / {total} 頁  ({pct}%)')
            self.overall.setToolTip(f'本次選取 {metrics["books"]} 本；既有有效頁 {metrics["pages_before"]}；'
                                    f'新增頁 {metrics["pages_added"]}；覆寫更新頁 {metrics["pages_updated"]}；'
                                    f'目前輸出頁 {metrics["pages_available"]}（執行中為檔案進展，結束時驗證）')
        self.update_summary()
        self.show_log()

    def render_job_row(self, row, job):
        status = job['status']
        # Queue wording is display-only; scheduling still uses the original raw status.
        display = ('排隊中' if (status == '待處理' and self.lifecycle == Lifecycle.RUNNING) or job.get('lane_waiting')
                   else status)
        warnings = (job.get('lane_event') or {}).get('warnings', 0)
        if status == '已完成' and warnings:
            display = f'已完成（{warnings} 頁需檢查）'
        elif job.get('archive_error'):
            display = '翻譯完成／清理失敗' if status == '已完成' else '清理待確認'
        elif job.get('archived'):
            display = '已完成（已清理）'
        item = self.table.item(row, 1)
        if item.text() != display or item.data(Qt.ItemDataRole.UserRole) != status:
            icon, tone = STATUS_PRESENTATION.get(display, ('clock', 'muted'))
            if job.get('archived'):
                icon, tone = 'check', 'success'
            elif job.get('archive_error'):
                icon, tone = 'warning', 'warning'
            if status == '已完成' and warnings:
                icon, tone = 'warning', 'warning'
            item.setText(display)
            item.setIcon(action_icon(icon, THEME[tone]))
            item.setForeground(QColor(THEME[tone]))
            item.setData(Qt.ItemDataRole.UserRole, status)
            item.setData(STATUS_TONE_ROLE, tone)
        tint_key = ('info' if display == '執行中'
                    else 'error' if status in ('失敗', '異常退出', '清理失敗')
                    else 'warning' if (status == '已完成' and warnings) or status in ('停滯逾時', '總時間逾時')
                    else None)
        if item.data(ROW_TINT_ROLE) != tint_key:
            item.setData(ROW_TINT_ROLE, tint_key)
            self.table.viewport().update()
        pages = (job.get('lane_event') or {}).get('warning_pages')
        item.setToolTip('\n'.join(p for p in pages if isinstance(p, str)) if isinstance(pages, list) else '')
        done, total = min(job['done'], job['total']), job['total']
        progress = self.table.item(row, 2)
        value = (done, total, status)
        if progress.data(PROGRESS_ROLE) != value:
            progress.setData(PROGRESS_ROLE, value)
        text = f'{done} / {total}'
        if progress.text() != text:
            progress.setText(text)
        progress.setToolTip(f'{text} 頁；{display}。檔案進度不代表程序已成功退出。')
        elapsed = batch.elapsed_text(job['start'], job['end'])
        if self.table.item(row, 3).text() != elapsed:
            self.table.item(row, 3).setText(elapsed)

    def show_log(self):
        self.update_row_actions()
        row = self.table.currentRow()
        if row < 0 or row >= len(self.jobs):
            self.log_error_badge.hide()
            self.log_warn_badge.hide()
            return
        job = self.jobs[row]
        tail = job['tail']
        lines = tail.splitlines()
        levels = [classify_log_line(line) for line in lines]
        err_count = sum(level == 'error' for level in levels)
        warn_count = sum(level == 'warning' for level in levels)
        log_visible = self.log_toggle.isChecked()
        self.log_error_badge.setText(f'錯誤 {err_count}')
        self.log_error_badge.setVisible(log_visible and err_count > 0)
        self.log_warn_badge.setText(f'警告 {warn_count}')
        self.log_warn_badge.setVisible(log_visible and warn_count > 0)
        if self.log_errors_only.isChecked():
            matched = [line for line, level in zip(lines, levels) if level in ('error', 'warning')]
            tail = '\n'.join(matched) if matched else '（此書目前無錯誤或警告訊息）'
        text = (str(job['path']) + '\n\n' if job['path'] else '') + tail
        if self.log.toPlainText() != text:
            scrollbar = self.log.verticalScrollBar()
            follow = self.log_follow and scrollbar.value() >= scrollbar.maximum() - 3
            previous = scrollbar.value()
            self.log.setPlainText(text)
            scrollbar.setValue(scrollbar.maximum() if follow else previous)

    def open_log_for(self, row):
        if 0 <= row < len(self.jobs) and self.jobs[row].get('path'):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.jobs[row]['path'])))

    def open_log(self):
        self.open_log_for(self.table.currentRow())

    def open_result_for(self, row):
        if 0 <= row < len(self.jobs):
            path = self.jobs[row]['book'] / 'result'
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.exists() else path.parent)))

    def open_result(self):
        self.open_result_for(self.table.currentRow())

    def preview_book_for(self, row, warnings_only=False):
        if not 0 <= row < len(self.jobs):
            return None
        job = self.jobs[row]
        pages = collect_book_preview_pages(job)
        if not pages:
            QMessageBox.information(self, '無法預覽', '此書目前沒有可預覽的原圖或譯圖檔案。')
            return None
        dialog = PagePreviewDialog(
            job['book'].name, job['book'], pages,
            archived=bool(job.get('archived')),
            start_warnings_only=warnings_only,
            parent=self,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        self._preview_dialog = dialog
        return dialog

    def build_table_menu(self, row):
        if not 0 <= row < len(self.jobs):
            return None
        job = self.jobs[row]
        menu = QMenu(self)
        preview_act = menu.addAction('快速預覽成品頁（原圖／譯圖）')
        preview_act.triggered.connect(lambda: self.preview_book_for(row, warnings_only=False))
        warnings = int((job.get('lane_event') or {}).get('warnings') or 0)
        if warnings > 0:
            warn_act = menu.addAction(f'快速預覽需檢查頁（{warnings} 頁）')
            warn_act.triggered.connect(lambda: self.preview_book_for(row, warnings_only=True))
        menu.addSeparator()
        open_out = menu.addAction('開啟輸出資料夾')
        open_out.triggered.connect(lambda: self.open_result_for(row))
        open_log = menu.addAction('查看完整日誌')
        open_log.setEnabled(bool(job.get('path')))
        open_log.triggered.connect(lambda: self.open_log_for(row))
        menu.addSeparator()
        copy_name = menu.addAction('複製書名')
        copy_name.triggered.connect(lambda: QApplication.clipboard().setText(job['book'].name))
        copy_path = menu.addAction('複製書籍路徑')
        copy_path.triggered.connect(lambda: QApplication.clipboard().setText(str(job['book'])))
        return menu

    def show_table_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        row = index.row()
        self.table.selectRow(row)
        menu = self.build_table_menu(row)
        if menu is not None:
            menu.exec(self.table.viewport().mapToGlobal(pos))

    def mousePressEvent(self, event):
        # Include the narrow outer edge above/beside the custom titlebar.
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self.titlebar.geometry().bottom():
            if self.windowHandle():
                self.windowHandle().startSystemMove()
                return
        super().mousePressEvent(event)

    def closeEvent(self, event):
        if self.has_owned_processes():
            QMessageBox.information(self, '工作尚未結束', '成品清理中，請等待完成後再關閉。' if self.archive_worker is not None
                                    else '請先停止工作，等待子程序結束後再關閉視窗。')
            event.ignore()
            return
        self.closing = True
        self.check_delay.stop()
        self.cancel_pending_start()
        self.backend_generation += 1
        self.queued_check = None
        self.sync_ui()
        if self.backend_worker is not None:
            event.ignore()  # Finish asynchronously; never destroy a running QThread.
            return
        self.timer.stop()
        if getattr(self, 'taskbar', None) is not None:
            self.taskbar.clear(int(self.winId()) if self.isVisible() else 0)
            self.taskbar.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont('Microsoft JhengHei UI', 10))
    apply_theme(app)
    panel = Panel()
    if len(sys.argv) > 1:
        panel.root.setText(sys.argv[1])
    if panel.root.text().strip() and (len(sys.argv) > 1 or panel.auto_scan):
        QTimer.singleShot(0, panel.scan)
    panel.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
