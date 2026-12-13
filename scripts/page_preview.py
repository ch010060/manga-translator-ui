"""Side-by-side original vs translated manga page quick preview dialog."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from string import Template

from PyQt6.QtCore import QSize, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QImageReader, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout,
)

from batch_job_runtime import source_images

_MAX_DECODE_DIM = 1600
_CACHE_LIMIT = 8

_THEME = {
    'window': '#111923', 'surface': '#1b2836', 'control': '#24364a',
    'border': '#3d566e', 'separator': '#2a4054', 'primary': '#2584e8',
    'hover': '#304b65', 'disabled': '#202d3b', 'warning': '#f0bd70',
    'info': '#85c9ff', 'text': '#e7edf5', 'muted': '#9db0c6',
}

_PREVIEW_STYLE = Template("""
QDialog { background:$window; color:$text; font-family:'Microsoft JhengHei UI'; font-size:13px; }
QFrame#previewPane { background:#0d1620; border:1px solid $border; border-radius:8px; }
QLabel#paneHeader { color:$muted; font-weight:600; font-size:12px; padding:4px 8px;
 background:$surface; border-bottom:1px solid $separator;
 border-top-left-radius:7px; border-top-right-radius:7px; }
QLabel#previewTitle { font-size:15px; font-weight:700; color:$text; }
QLabel#previewMeta { color:$muted; font-family:'Cascadia Mono','Consolas'; font-size:12px; }
QLabel#previewWarnBadge { color:#ffd791; background:#4c3b20; border:1px solid #9c793d;
 border-radius:9px; padding:2px 9px; font-size:12px; font-weight:600; }
QLabel#previewPlaceholder { color:$muted; font-size:13px; }
QComboBox { background:#0d1823; color:$text; border:1px solid $border; border-radius:6px;
 padding:4px 8px; min-width:150px; }
QComboBox QAbstractItemView { background:$control; color:$text; selection-background-color:#254e72; }
QPushButton { color:$text; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #2c4055,stop:1 #203044);
 border:1px solid #516b84; border-radius:6px; padding:5px 10px; min-height:22px; font-size:12px; }
QPushButton:hover { background:$hover; border-color:$info; }
QPushButton:disabled { color:#75889d; background:$disabled; border-color:#34475b; }
QPushButton#primary { background:$primary; border-color:#65b3ff; color:white; font-weight:600; }
""").substitute(_THEME)


@dataclass(frozen=True)
class PreviewPage:
    name: str
    source: Path | None
    output: Path | None
    warning: bool


def _warning_tokens(job: dict) -> tuple[set[str], set[str]]:
    raw = (job.get('lane_event') or {}).get('warning_pages')
    names: set[str] = set()
    stems: set[str] = set()
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry.strip():
                p = Path(entry.strip())
                names.add(p.name.casefold())
                stems.add(p.stem.casefold())
    return names, stems


def collect_book_preview_pages(job: dict) -> list[PreviewPage]:
    """Pair source and translated images for one book job, including archived books."""
    book = Path(job['book'])
    archived = bool(job.get('archived'))
    warn_names, warn_stems = _warning_tokens(job)
    outputs = [Path(p) for p in (job.get('outputs') or ())]
    sources = [] if archived else [p for p in source_images(book) if p.is_file()]
    source_by_name = {p.name.casefold(): p for p in sources}
    sources_by_stem: dict[str, list[Path]] = {}
    for p in sources:
        sources_by_stem.setdefault(p.stem.casefold(), []).append(p)
    outputs_by_stem: dict[str, list[Path]] = {}
    for p in outputs:
        outputs_by_stem.setdefault(p.stem.casefold(), []).append(p)

    pages: list[PreviewPage] = []
    used_sources: set[Path] = set()

    for out in outputs:
        name_key = out.name.casefold()
        stem_key = out.stem.casefold()
        unambiguous_stem = (
            len(sources_by_stem.get(stem_key, ())) <= 1
            and len(outputs_by_stem.get(stem_key, ())) <= 1
        )
        src = source_by_name.get(name_key)
        if src is None and unambiguous_stem:
            cands = sources_by_stem.get(stem_key, ())
            if len(cands) == 1 and cands[0] not in used_sources:
                src = cands[0]
        if src is not None:
            if src.resolve() == out.resolve():
                src = None
            else:
                used_sources.add(src)
        out_path = out if out.is_file() else None
        if src is None and out_path is None:
            continue
        display_name = (src or out).name
        is_warn = (
            display_name.casefold() in warn_names
            or name_key in warn_names
            or (unambiguous_stem and stem_key in warn_stems)
        )
        pages.append(PreviewPage(name=display_name, source=src, output=out_path, warning=is_warn))

    for src in sources:
        if src in used_sources:
            continue
        stem_key = src.stem.casefold()
        unambiguous_stem = (
            len(sources_by_stem.get(stem_key, ())) <= 1
            and len(outputs_by_stem.get(stem_key, ())) <= 1
        )
        is_warn = src.name.casefold() in warn_names or (unambiguous_stem and stem_key in warn_stems)
        pages.append(PreviewPage(name=src.name, source=src, output=None, warning=is_warn))
    return pages


def _load_bounded_pixmap(path: Path) -> QPixmap:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > _MAX_DECODE_DIM:
        scaled = size.scaled(_MAX_DECODE_DIM, _MAX_DECODE_DIM, Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull():
        return QPixmap()
    return QPixmap.fromImage(image)


class _ImagePane(QFrame):
    def __init__(self, header_text: str, empty_text: str, parent=None):
        super().__init__(parent)
        self.setObjectName('previewPane')
        self._empty_text = empty_text
        self._pixmap = QPixmap()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = QLabel(header_text)
        self.header.setObjectName('paneHeader')
        layout.addWidget(self.header)
        self.canvas = QLabel(empty_text)
        self.canvas.setObjectName('previewPlaceholder')
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.canvas.setMinimumSize(240, 320)
        layout.addWidget(self.canvas, 1)

    def set_image(self, pixmap: QPixmap, empty_text: str | None = None) -> None:
        self._pixmap = pixmap
        if empty_text is not None:
            self._empty_text = empty_text
        self._refresh_scaled()

    def _refresh_scaled(self) -> None:
        if self._pixmap.isNull():
            self.canvas.setPixmap(QPixmap())
            self.canvas.setText(self._empty_text)
            return
        avail = self.canvas.size() - QSize(12, 12)
        if avail.width() < 20 or avail.height() < 20:
            avail = QSize(420, 520)
        scaled = self._pixmap.scaled(
            avail, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
        )
        self.canvas.setText('')
        self.canvas.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._pixmap.isNull():
            self._refresh_scaled()


class PagePreviewDialog(QDialog):
    """Non-blocking side-by-side preview for original and translated manga pages."""

    def __init__(self, book_name: str, book_dir: Path, pages: list[PreviewPage],
                 *, archived: bool = False, start_warnings_only: bool = False,
                 open_external=None, parent=None):
        super().__init__(parent)
        self.setObjectName('page_preview_dialog')
        self.setWindowTitle(f'快速預覽 — {book_name}')
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(1040, 740)
        self.setMinimumSize(820, 560)
        self.setStyleSheet(_PREVIEW_STYLE)
        self._book_dir = Path(book_dir)
        self._archived = archived
        self._all_pages = list(pages)
        self._visible_pages: list[PreviewPage] = []
        self._index = 0
        self._cache: OrderedDict[Path, QPixmap] = OrderedDict()
        self._open_external = open_external or (lambda p: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.title_label = QLabel(book_name)
        self.title_label.setObjectName('previewTitle')
        header.addWidget(self.title_label)
        self.meta_label = QLabel()
        self.meta_label.setObjectName('previewMeta')
        header.addWidget(self.meta_label)
        self.warn_badge = QLabel('⚠ 需檢查（原文回退）')
        self.warn_badge.setObjectName('previewWarnBadge')
        self.warn_badge.hide()
        header.addWidget(self.warn_badge)
        header.addStretch()
        warn_count = sum(p.warning for p in self._all_pages)
        self.warnings_only_check = QCheckBox(f'僅看需檢查頁（{warn_count}）')
        self.warnings_only_check.setObjectName('preview_warnings_only')
        self.warnings_only_check.setEnabled(warn_count > 0)
        self.warnings_only_check.setChecked(bool(start_warnings_only and warn_count > 0))
        self.warnings_only_check.toggled.connect(self._rebuild_visible_pages)
        header.addWidget(self.warnings_only_check)
        layout.addLayout(header)

        panes = QHBoxLayout()
        panes.setSpacing(10)
        src_empty = '原圖已於自動清理時移除' if archived else '找不到原圖檔案'
        self.source_pane = _ImagePane('原圖', src_empty)
        self.output_pane = _ImagePane('譯圖', '尚未產生譯圖')
        panes.addWidget(self.source_pane, 1)
        panes.addWidget(self.output_pane, 1)
        layout.addLayout(panes, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.prev_button = QPushButton('← 上一頁')
        self.prev_button.setObjectName('preview_prev')
        self.prev_button.clicked.connect(lambda: self.step(-1))
        footer.addWidget(self.prev_button)
        self.page_combo = QComboBox()
        self.page_combo.setObjectName('preview_page_combo')
        self.page_combo.currentIndexChanged.connect(self._on_combo_changed)
        footer.addWidget(self.page_combo)
        self.next_button = QPushButton('下一頁 →')
        self.next_button.setObjectName('preview_next')
        self.next_button.clicked.connect(lambda: self.step(1))
        footer.addWidget(self.next_button)
        footer.addStretch()
        self.open_image_button = QPushButton('開啟譯圖檔案')
        self.open_image_button.setObjectName('preview_open_image')
        self.open_image_button.clicked.connect(self._open_current_output)
        footer.addWidget(self.open_image_button)
        self.open_folder_button = QPushButton('開啟輸出資料夾')
        self.open_folder_button.setObjectName('preview_open_folder')
        self.open_folder_button.clicked.connect(self._open_book_folder)
        footer.addWidget(self.open_folder_button)
        close_button = QPushButton('關閉')
        close_button.setObjectName('primary')
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        layout.addLayout(footer)

        self._shortcuts = [
            QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=lambda: self.step(-1)),
            QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=lambda: self.step(1)),
        ]
        self._rebuild_visible_pages()

    def _cached_pixmap(self, path: Path | None) -> QPixmap:
        if path is None or not path.is_file():
            return QPixmap()
        cached = self._cache.get(path)
        if cached is not None:
            self._cache.move_to_end(path)
            return cached
        pix = _load_bounded_pixmap(path)
        if not pix.isNull():
            self._cache[path] = pix
            while len(self._cache) > _CACHE_LIMIT:
                self._cache.popitem(last=False)
        return pix

    def _rebuild_visible_pages(self) -> None:
        current = self.current_page()
        if self.warnings_only_check.isChecked():
            self._visible_pages = [p for p in self._all_pages if p.warning]
        else:
            self._visible_pages = list(self._all_pages)
        self.page_combo.blockSignals(True)
        self.page_combo.clear()
        for idx, page in enumerate(self._visible_pages, 1):
            prefix = '⚠ ' if page.warning else ''
            self.page_combo.addItem(f'{idx}. {prefix}{page.name}')
        self.page_combo.blockSignals(False)
        if not self._visible_pages:
            self._index = 0
            self._render_current()
            return
        if current in self._visible_pages:
            self._index = self._visible_pages.index(current)
        else:
            self._index = 0
        self.page_combo.blockSignals(True)
        self.page_combo.setCurrentIndex(self._index)
        self.page_combo.blockSignals(False)
        self._render_current()

    def current_page(self) -> PreviewPage | None:
        if 0 <= self._index < len(self._visible_pages):
            return self._visible_pages[self._index]
        return None

    def _on_combo_changed(self, index: int) -> None:
        if 0 <= index < len(self._visible_pages) and index != self._index:
            self._index = index
            self._render_current()

    def step(self, delta: int) -> None:
        if not self._visible_pages:
            return
        target = max(0, min(len(self._visible_pages) - 1, self._index + delta))
        if target != self._index:
            self._index = target
            self.page_combo.blockSignals(True)
            self.page_combo.setCurrentIndex(target)
            self.page_combo.blockSignals(False)
            self._render_current()

    def _render_current(self) -> None:
        page = self.current_page()
        total = len(self._visible_pages)
        if page is None:
            self.meta_label.setText('0 / 0 頁')
            self.warn_badge.hide()
            self.source_pane.set_image(QPixmap(), '沒有可預覽的頁面')
            self.output_pane.set_image(QPixmap(), '沒有可預覽的頁面')
            self.prev_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.open_image_button.setEnabled(False)
            return
        self.meta_label.setText(f'{self._index + 1} / {total} 頁  ·  {page.name}')
        self.warn_badge.setVisible(page.warning)
        src_empty = '原圖已於自動清理時移除' if self._archived else '找不到原圖檔案'
        self.source_pane.set_image(self._cached_pixmap(page.source), src_empty)
        self.output_pane.set_image(self._cached_pixmap(page.output), '尚未產生譯圖')
        self.prev_button.setEnabled(self._index > 0)
        self.next_button.setEnabled(self._index < total - 1)
        self.open_image_button.setEnabled(page.output is not None and page.output.is_file())

    def _open_current_output(self) -> None:
        page = self.current_page()
        if page is not None and page.output is not None and page.output.is_file():
            self._open_external(page.output)

    def _open_book_folder(self) -> None:
        result_dir = self._book_dir / 'result'
        self._open_external(result_dir if result_dir.exists() else self._book_dir)
