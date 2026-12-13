"""Tests for PR C: side-by-side original/translated manga page quick preview dialog."""
import unittest
from pathlib import Path

from PIL import Image

import test_batch_panel_p1 as fixtures
from page_preview import PagePreviewDialog, collect_book_preview_pages

panel = fixtures.panel


class PagePreviewTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.P1Tests.setUpClass.__func__)
    setUp = fixtures.P1Tests.setUp
    tearDown = fixtures.P1Tests.tearDown
    beat = fixtures.P1Tests.beat
    pump = fixtures.P1Tests.pump
    book = fixtures.P1Tests.book
    existing = fixtures.P1Tests.existing
    ready_library = fixtures.P1Tests.ready_library

    def test_collect_pairs_warnings_partial_and_archived_books(self):
        book = self.book('vol_warn')
        # Add a third page with only source (not yet translated) and translate pages 1 & 2.
        Image.new('RGB', (64, 96), (40, 50, 60)).save(book / '003.png')
        self.existing(book, ('001.png', '002.png'))
        self.window.scan()
        job = self.window.jobs[0]
        job['lane_event'] = {'warnings': 1, 'warning_pages': [str(book / '002.png')]}

        pages = collect_book_preview_pages(job)
        self.assertEqual([p.name for p in pages], ['001.png', '002.png', '003.png'])
        self.assertTrue(pages[0].source.is_file() and pages[0].output.is_file())
        self.assertFalse(pages[0].warning)
        self.assertTrue(pages[1].warning)
        self.assertTrue(pages[2].source.is_file() and pages[2].output is None)

        # Archived book keeps outputs at root and clears source preview cleanly.
        archived_dir = self.root / 'vol_archived'
        archived_dir.mkdir()
        out_img = archived_dir / '001.png'
        Image.new('RGB', (48, 64), (10, 90, 120)).save(out_img)
        archived_pages = collect_book_preview_pages({
            'book': archived_dir, 'outputs': [out_img], 'archived': True,
            'lane_event': {'warnings': 0, 'warning_pages': []},
        })
        self.assertEqual(len(archived_pages), 1)
        self.assertIsNone(archived_pages[0].source)
        self.assertEqual(archived_pages[0].output, out_img)

    def test_collect_preserves_distinct_sources_sharing_stem_and_supports_format_conversion(self):
        book = self.root / 'vol_shared_stem'
        result = book / 'result'
        result.mkdir(parents=True)
        # Shared stem 001.jpg + 001.png (both translated), warning only on 001.jpg.
        src_jpg, src_png = book / '001.jpg', book / '001.png'
        out_jpg, out_png = result / '001.jpg', result / '001.png'
        # Unambiguous format-converted pair: 002.jpg -> result/002.webp.
        src_conv, out_conv = book / '002.jpg', result / '002.webp'
        # Shared stem 003.jpg (no output yet) + 003.png (translated).
        src3_jpg, src3_png, out3_png = book / '003.jpg', book / '003.png', result / '003.png'
        for p in (src_jpg, src_png, out_jpg, out_png, src_conv, out_conv, src3_jpg, src3_png, out3_png):
            Image.new('RGB', (32, 32), (20, 40, 60)).save(p)

        pages = collect_book_preview_pages({
            'book': book,
            'outputs': [out_jpg, out_png, out_conv, out3_png],
            'archived': False,
            'lane_event': {'warnings': 2, 'warning_pages': [str(src_jpg), str(src_conv)]},
        })
        by_name = {p.name: p for p in pages}
        self.assertEqual(set(by_name), {'001.jpg', '001.png', '002.jpg', '003.png', '003.jpg'})
        self.assertEqual((by_name['001.jpg'].source, by_name['001.jpg'].output, by_name['001.jpg'].warning),
                         (src_jpg, out_jpg, True))
        self.assertEqual((by_name['001.png'].source, by_name['001.png'].output, by_name['001.png'].warning),
                         (src_png, out_png, False))
        self.assertEqual((by_name['002.jpg'].source, by_name['002.jpg'].output, by_name['002.jpg'].warning),
                         (src_conv, out_conv, True))
        self.assertEqual((by_name['003.png'].source, by_name['003.png'].output), (src3_png, out3_png))
        self.assertEqual((by_name['003.jpg'].source, by_name['003.jpg'].output), (src3_jpg, None))

    def test_preview_dialog_navigation_warning_filter_and_external_open(self):
        book = self.book('vol_nav')
        Image.new('RGB', (80, 120), (30, 60, 90)).save(book / '003.png')
        self.existing(book, ('001.png', '002.png'))
        self.window.scan()
        job = self.window.jobs[0]
        job['lane_event'] = {'warnings': 1, 'warning_pages': ['002.png']}
        pages = collect_book_preview_pages(job)

        opened = []
        dialog = PagePreviewDialog(
            book.name, book, pages, start_warnings_only=True,
            open_external=lambda p: opened.append(Path(p)), parent=self.window,
        )
        try:
            # Starts filtered to the single warning page 002.png.
            self.assertTrue(dialog.warnings_only_check.isChecked())
            self.assertEqual(dialog.current_page().name, '002.png')
            self.assertFalse(dialog.warn_badge.isHidden())
            self.assertFalse(dialog.prev_button.isEnabled())
            self.assertFalse(dialog.next_button.isEnabled())

            # Uncheck warnings-only -> shows all 3 pages, stays on 002.png, allows stepping.
            dialog.warnings_only_check.setChecked(False)
            self.assertEqual(dialog.page_combo.count(), 3)
            self.assertEqual(dialog.current_page().name, '002.png')
            dialog.step(1)
            self.assertEqual(dialog.current_page().name, '003.png')
            self.assertFalse(dialog.open_image_button.isEnabled())  # 003.png has no output yet
            dialog.step(-2)
            self.assertEqual(dialog.current_page().name, '001.png')
            self.assertTrue(dialog.open_image_button.isEnabled())

            dialog.open_image_button.click()
            dialog.open_folder_button.click()
            self.assertEqual(opened[0], book / 'result' / '001.png')
            self.assertEqual(opened[1], book / 'result')
        finally:
            dialog.close()

    def test_context_menu_exposes_warning_preview_shortcut_and_launches_dialog(self):
        book = self.book('vol_menu')
        self.existing(book, ('001.png', '002.png'))
        self.window.scan()
        self.window.jobs[0]['lane_event'] = {'warnings': 1, 'warning_pages': ['002.png']}

        menu = self.window.build_table_menu(0)
        actions = {a.text(): a for a in menu.actions() if not a.isSeparator()}
        self.assertIn('快速預覽成品頁（原圖／譯圖）', actions)
        self.assertIn('快速預覽需檢查頁（1 頁）', actions)

        dialog = self.window.preview_book_for(0, warnings_only=True)
        try:
            self.assertIsNotNone(dialog)
            self.assertEqual(dialog.objectName(), 'page_preview_dialog')
            self.assertTrue(dialog.warnings_only_check.isChecked())
            self.assertEqual(dialog.current_page().name, '002.png')
        finally:
            dialog.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
