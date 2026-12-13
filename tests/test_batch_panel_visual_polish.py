"""Tests for PR A visual polish: status pill badges, empty state & drag-drop, log counters, backend chip."""
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QMimeData, QPoint, QPointF, QRect, Qt, QUrl
from PyQt6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPainter, QPixmap
from PyQt6.QtWidgets import QStyleOptionViewItem

import test_batch_panel_p1 as fixtures

panel = fixtures.panel


class VisualPolishTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.P1Tests.setUpClass.__func__)
    setUp = fixtures.P1Tests.setUp
    tearDown = fixtures.P1Tests.tearDown
    beat = fixtures.P1Tests.beat
    pump = fixtures.P1Tests.pump
    book = fixtures.P1Tests.book
    existing = fixtures.P1Tests.existing
    ready_library = fixtures.P1Tests.ready_library

    def test_status_badge_delegate_paints_pills_and_preserves_item_contracts(self):
        self.ready_library(3)
        delegate = self.window.table.itemDelegateForColumn(1)
        self.assertIsInstance(delegate, panel.StatusBadgeDelegate)
        self.window.jobs[0]['status'] = '執行中'
        self.window.jobs[1].update(status='已完成', lane_event={'warnings': 2, 'warning_pages': ['001.png']})
        self.window.jobs[2]['status'] = '失敗'
        for row, job in enumerate(self.window.jobs):
            self.window.render_job_row(row, job)
        self.assertEqual(self.window.table.item(0, 1).data(panel.STATUS_TONE_ROLE), 'info')
        self.assertEqual(self.window.table.item(1, 1).data(panel.STATUS_TONE_ROLE), 'warning')
        self.assertIn('2 頁需檢查', self.window.table.item(1, 1).text())
        self.assertEqual(self.window.table.item(2, 1).data(panel.STATUS_TONE_ROLE), 'error')

        # Render the status pill into an offscreen pixmap and verify the colored status dot paints.
        pixmap = QPixmap(196, panel.ROW_HEIGHT)
        pixmap.fill(QColor(panel.THEME['table']))
        painter = QPainter(pixmap)
        opt = QStyleOptionViewItem()
        opt.rect = QRect(0, 0, 196, panel.ROW_HEIGHT)
        opt.widget = self.window.table
        delegate.paint(painter, opt, self.window.table.model().index(2, 1))
        painter.end()
        img = pixmap.toImage()
        self.assertTrue(any(img.pixelColor(x, y) == QColor(panel.STATUS_BADGE_STYLE['error'][1])
                            for x in range(10, 30) for y in range(10, panel.ROW_HEIGHT - 10)))

    def test_empty_overlay_and_filter_reset_button(self):
        self.window.show()
        self.app.processEvents()
        self.assertFalse(self.window.empty_overlay.isHidden())
        self.assertIn('拖放書庫資料夾', self.window.empty_title.text())
        self.assertTrue(self.window.empty_reset_button.isHidden())

        self.ready_library(2)
        self.app.processEvents()
        self.assertTrue(self.window.empty_overlay.isHidden())

        self.window.search.setText('no_such_book_xyz')
        self.app.processEvents()
        self.assertFalse(self.window.empty_overlay.isHidden())
        self.assertIn('沒有符合', self.window.empty_title.text())
        self.assertFalse(self.window.empty_reset_button.isHidden())

        self.window.empty_reset_button.click()
        self.app.processEvents()
        self.assertEqual(self.window.search.text(), '')
        self.assertEqual(self.window.active_filter, 'all')
        self.assertTrue(self.window.empty_overlay.isHidden())

    def test_drag_and_drop_directory_scans_when_idle_and_blocks_while_running(self):
        dropped_lib = self.root / 'dropped_library'
        book_dir = dropped_lib / 'vol_01'
        book_dir.mkdir(parents=True)
        from PIL import Image
        Image.new('RGB', (16, 16), (10, 20, 30)).save(book_dir / '001.png')

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(dropped_lib))])
        enter = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.window.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())

        drop = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.window.dropEvent(drop)
        self.assertTrue(drop.isAccepted())
        self.assertEqual(Path(self.window.root.text()), dropped_lib)
        self.assertEqual([j['book'].name for j in self.window.jobs], ['vol_01'])

        # File drops (non-directory) are ignored.
        file_mime = QMimeData()
        file_mime.setUrls([QUrl.fromLocalFile(str(book_dir / '001.png'))])
        bad_enter = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, file_mime,
                                    Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.window.dragEnterEvent(bad_enter)
        self.assertFalse(bad_enter.isAccepted())

        # Directory drops are blocked while RUNNING.
        self.window.transition(panel.Lifecycle.RUNNING)
        running_enter = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.window.dragEnterEvent(running_enter)
        self.assertFalse(running_enter.isAccepted())
        self.window.transition(panel.Lifecycle.FINISHED)

    def test_log_counter_badges_and_clickable_backend_chip(self):
        self.ready_library(1)
        self.window.show()
        self.window.jobs[0]['tail'] = (
            '[LANE_EVENT] {"event": "book_done", "book": "a", "error": null, "failed": 0, "warnings": 0}\n'
            '[SakuraTranslator] WARNING: retry 1\n'
            '[SakuraTranslator] WARNING: retry 2\n'
            '[manga_translator] ERROR: boom\n'
        )
        self.window.table.selectRow(0)
        self.assertTrue(self.window.log_error_badge.isHidden())
        self.assertTrue(self.window.log_warn_badge.isHidden())

        self.window.log_toggle.setChecked(True)
        self.app.processEvents()
        self.assertFalse(self.window.log_error_badge.isHidden())
        self.assertFalse(self.window.log_warn_badge.isHidden())
        self.assertEqual(self.window.log_error_badge.text(), '錯誤 1')
        self.assertEqual(self.window.log_warn_badge.text(), '警告 2')

        self.window.log_toggle.setChecked(False)
        self.assertTrue(self.window.log_error_badge.isHidden())
        self.assertTrue(self.window.log_warn_badge.isHidden())

        # Backend health chip tone & click-to-recheck.
        self.window.display_backend_result(True, 'ok', 'sakura')
        self.assertEqual(self.window.backend_chip.property('tone'), 'success')
        self.window.display_backend_result(False, 'down', '')
        self.assertEqual(self.window.backend_chip.property('tone'), 'error')
        with patch.object(self.window, 'check_backend') as recheck:
            self.window.backend_chip.clicked.emit()
        recheck.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)
