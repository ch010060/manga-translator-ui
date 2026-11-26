import logging

import pytest

from manga_translator.translators.sakura import SakuraTranslator


@pytest.mark.parametrize("text", ["", "啊"])
def test_repeat_detection_handles_short_responses(text):
    translator = SakuraTranslator.__new__(SakuraTranslator)
    translator.logger = logging.getLogger(__name__)
    assert translator.detect_and_caculate_repeats(text, 3) == (
        False, text, 0, "", 3
    )
    assert translator._detect_repeats(text, 3) is False
    assert translator._get_repeat_count(text, 3) == 0


def test_repeat_detection_preserves_repeated_text_handling():
    translator = SakuraTranslator.__new__(SakuraTranslator)
    translator.logger = logging.getLogger(__name__)
    assert translator.detect_and_caculate_repeats("abcabcabc", 3) == (
        True, "abc", 3, "abc", 3
    )
    assert translator._detect_repeats("abcabcabc", 3) is True
