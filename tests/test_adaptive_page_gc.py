"""Contract tests for adaptive bounded end-of-page GC watermark."""
from manga_translator.manga_translator import MangaTranslator


def test_should_run_page_gc_triggers_on_interval_and_rss_delta():
    t = object.__new__(MangaTranslator)
    rss_values = iter([
        1000 * 1024 * 1024,  # page 1: baseline set -> False
        1050 * 1024 * 1024,  # page 2: +50MB -> False
        1100 * 1024 * 1024,  # page 3: +100MB -> False
        1120 * 1024 * 1024,  # page 4: interval hit -> True
    ])
    t._current_process_rss = lambda: next(rss_values)

    assert [t._should_run_page_gc() for _ in range(4)] == [False, False, False, True]

    # Reset after GC and verify immediate trigger on +256MB RSS jump
    t._pages_since_gc = 0
    t._rss_after_gc = 1000 * 1024 * 1024
    t._current_process_rss = lambda: 1300 * 1024 * 1024
    assert t._should_run_page_gc() is True
