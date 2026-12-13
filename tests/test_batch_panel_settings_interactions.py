"""Tests for Batch Console grouped settings dialog and table row interactions."""
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QGroupBox, QLabel, QPushButton, QSpinBox

import test_batch_panel_p1 as fixtures

panel = fixtures.panel


class SettingsAndInteractionTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.P1Tests.setUpClass.__func__)
    setUp = fixtures.P1Tests.setUp
    tearDown = fixtures.P1Tests.tearDown
    beat = fixtures.P1Tests.beat
    pump = fixtures.P1Tests.pump
    book = fixtures.P1Tests.book
    existing = fixtures.P1Tests.existing
    ready_library = fixtures.P1Tests.ready_library

    def test_grouped_batch_settings_dialog_localization_and_lane_hint(self):
        seen = {}

        def inspect():
            dialog = QApplication.activeModalWidget()
            try:
                self.assertIsNotNone(dialog)
                self.assertEqual(dialog.objectName(), 'batch_settings_dialog')
                groups = [g.title() for g in dialog.findChildren(QGroupBox)]
                self.assertEqual(groups, ['效能與並行 Lane', '穩定度與記憶體保護', '圖片與輸出'])
                box = dialog.findChild(QDialogButtonBox)
                self.assertEqual(box.button(QDialogButtonBox.StandardButton.Ok).text(), '確定')
                self.assertEqual(box.button(QDialogButtonBox.StandardButton.Cancel).text(), '取消')

                lane_spin = dialog.findChild(QSpinBox, 'lane_books')
                hints = [lbl for lbl in dialog.findChildren(QLabel, 'settingsHint') if '子程序模式' in lbl.text()]
                self.assertEqual(len(hints), 1)
                hint = hints[0]
                # Fixture starts with lane_books=0 -> hint hidden; raising to >0 reveals hint.
                self.assertTrue(hint.isHidden())
                lane_spin.setValue(8)
                self.assertFalse(hint.isHidden())
                lane_spin.setValue(0)
                self.assertTrue(hint.isHidden())
                # Reset restores GUI default lane_books=12 -> hint visible again.
                dialog.findChild(QPushButton, 'reset_batch_defaults').click()
                self.assertEqual(lane_spin.value(), 12)
                self.assertFalse(hint.isHidden())
                seen['ok'] = True
            finally:
                if dialog is not None:
                    dialog.reject()

        QTimer.singleShot(0, inspect)
        self.window.batch_settings()
        self.assertTrue(seen.get('ok'))

    def test_row_action_buttons_double_click_and_context_menu(self):
        self.ready_library(2)
        self.window.table.clearSelection()
        self.window.table.setCurrentCell(-1, -1)
        self.window.update_row_actions()
        self.assertFalse(self.window.open_output_button.isEnabled())
        self.assertFalse(self.window.open_log_button.isEnabled())

        # Selecting a row without a log path enables output button only.
        self.window.table.selectRow(0)
        self.assertTrue(self.window.open_output_button.isEnabled())
        self.assertFalse(self.window.open_log_button.isEnabled())

        # Giving row 0 a log path enables the log button as well.
        log_path = self.root / 'book0.log'
        self.window.jobs[0]['path'] = log_path
        self.window.update_row_actions()
        self.assertTrue(self.window.open_log_button.isEnabled())

        # Double-clicking opens the book output/parent folder.
        with patch.object(panel.QDesktopServices, 'openUrl') as open_url:
            self.window.table.cellDoubleClicked.emit(0, 0)
        open_url.assert_called_once_with(QUrl.fromLocalFile(str(self.window.jobs[0]['book'])))

        # Context menu exposes actions, respects log availability, and copies text to clipboard.
        menu = self.window.build_table_menu(0)
        actions = {a.text(): a for a in menu.actions() if not a.isSeparator()}
        self.assertEqual(set(actions), {
            '快速預覽成品頁（原圖／譯圖）', '開啟輸出資料夾', '查看完整日誌', '複製書名', '複製書籍路徑',
        })
        self.assertTrue(actions['查看完整日誌'].isEnabled())

        actions['複製書名'].trigger()
        self.assertEqual(QApplication.clipboard().text(), self.window.jobs[0]['book'].name)
        actions['複製書籍路徑'].trigger()
        self.assertEqual(QApplication.clipboard().text(), str(self.window.jobs[0]['book']))

        with patch.object(panel.QDesktopServices, 'openUrl') as open_url:
            actions['查看完整日誌'].trigger()
        open_url.assert_called_once_with(QUrl.fromLocalFile(str(log_path)))

        # Row 1 has no log path -> log menu action is disabled.
        menu1 = self.window.build_table_menu(1)
        actions1 = {a.text(): a for a in menu1.actions() if not a.isSeparator()}
        self.assertFalse(actions1['查看完整日誌'].isEnabled())


if __name__ == '__main__':
    unittest.main(verbosity=2)
