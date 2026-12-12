import asyncio
import logging
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import httpx
import openai
from openai.types.chat import ChatCompletion

from manga_translator.translators.sakura import SakuraDict, SakuraTranslator, _QualityRequestBudget
from manga_translator.utils import Context


@pytest.mark.parametrize('path', ['', '   ', None])
def test_unconfigured_dictionary_is_silent(path, caplog):
    dictionary = SakuraDict(path, logging.getLogger(__name__))
    assert dictionary.get_dict_str() == ''
    assert not caplog.records


def test_missing_dictionary_warns_and_can_be_loaded_later(tmp_path, caplog):
    path = tmp_path / 'sakura.txt'
    dictionary = SakuraDict(str(path), logging.getLogger(__name__))
    assert dictionary.get_dict_str() == ''
    assert len(caplog.records) == 1 and str(path) in caplog.text
    path.write_text('冬->冬天', encoding='utf8')
    assert dictionary.get_dict_str() == '冬->冬天'


def _make_translator() -> SakuraTranslator:
    translator = SakuraTranslator.__new__(SakuraTranslator)
    translator.logger = logging.getLogger(__name__)
    translator.api_base = "http://127.0.0.1:8080/v1"
    translator.temperature = 0.3
    translator.top_p = 0.3
    translator.frequency_penalty = 0.1
    translator._current_style = "default"
    translator._emoji_pattern = SakuraTranslator.__init__.__globals__["re"].compile(r"[\U00010000-\U0010ffff]")
    translator._heart_pattern = SakuraTranslator.__init__.__globals__["re"].compile(r"❤")
    translator.sakura_dict = SimpleNamespace(get_dict_str=lambda: '')
    return translator


@pytest.mark.parametrize('source, reply, expected', [
    (['神の手…', '正直…'], '“神之手……”\n“说实话……”', ['神之手……', '说实话……']),
    (['あの…', '「大丈夫だから」'], '“那个……”\n““没事的。””', ['那个……', '“没事的。”']),
    (['「春」', '「秋」'], '““春””\n““秋””', ['““春””', '““秋””']),
    (['あの…', '「大丈夫だから」'], '“那个……”\n““没事的。”', ['“那个……”', '““没事的。”']),
    (['あの…', '題は「春」'], '“那个……”\n““春””', ['“那个……”', '““春””']),
    (['神の手…'], '“神之手……”', ['“神之手……”']),
    (['「神の手」', '正直…'], '“神之手”\n“说实话……”', ['“神之手”', '“说实话……”']),
    (['神の手…', '正直…'], '“神之手……”\n「说实话……」', ['“神之手……”', '说实话……']),
    (['神の手…', '正直…'], '“神”与“手”\n“说实话……”', ['“神”与“手”', '“说实话……”']),
])
def test_response_quote_wrappers(source, reply, expected):
    translator = _make_translator()
    translator._handle_translation_request = AsyncMock(return_value=reply)
    assert asyncio.run(translator._translate('JPN', 'CHS', source)) == expected
    translator._handle_translation_request.assert_awaited_once()


@pytest.mark.parametrize('source, reply, expected', [
    ('「元気で明るい子」になるようにって', '「「要成为活泼开朗的孩子」。」', '「要成为活泼开朗的孩子」。'),
    ('「一」「二」', '「一」「二」', '「一」「二」'),
    ('「一」「二」', '「「一」「二」」', '「一」「二」'),
    ('題は「春」', '标题是「春」', '标题是「春」'),
    ('題は「春」', '「标题是「春」', '标题是「春」'),
    ('「春」です', '「春」来了」', '「春」来了'),
    ('「春」', '「「春」」', '「春」'),
    ('春', '「「春」」', '春'),
])
def test_keep_quoted_source_spans(source, reply, expected):
    translator = _make_translator()
    translator._handle_translation_request = AsyncMock(return_value=reply)
    assert asyncio.run(translator._translate('JPN', 'CHS', [source])) == [expected]


def test_repeat_count_reports_max_below_threshold():
    translator = _make_translator()
    assert translator._get_repeat_count("あ" * 15, 20) == 15


def test_preprocess_preserves_small_kana_and_flattens_newlines():
    translator = _make_translator()
    processed = translator._preprocess_queries(["ガチャッ", "ドキッ", "あっ…", "一行目\n二行目"])
    assert processed == ["「ガチャッ」", "「ドキッ」", "「あっ…」", "「一行目 二行目」"]


def test_split_text_tolerates_outer_and_blank_newlines():
    translator = _make_translator()
    assert translator._split_text("\n「甲」\n\n「乙」\r\n") == ["「甲」", "「乙」"]


def test_faithful_long_sfx_and_repeated_lines_do_not_trigger_retry():
    translator = _make_translator()
    calls = []

    async def fake_handle(prompt):
        calls.append(prompt)
        raise AssertionError("Should not retry when translation matches input repeat scale")

    translator._handle_translation_request = fake_handle

    # Long repeated SFX: 25x ゴ -> 25x 轰
    sfx_queries = ["「" + "ゴ" * 25 + "」", "「大丈夫か！」"]
    sfx_resp = "「" + "轰" * 25 + "」\n「没事吧！」"
    assert asyncio.run(translator._check_translation_quality(sfx_queries, sfx_resp)) == [
        "「" + "轰" * 25 + "」",
        "「没事吧！」",
    ]
    assert calls == []

    # 22 identical short SFX lines
    repeated_queries = ["「ドキッ」"] * 22
    repeated_resp = "\n".join(["「噗通。」"] * 22)
    assert asyncio.run(translator._check_translation_quality(repeated_queries, repeated_resp)) == ["「噗通。」"] * 22
    assert calls == []


def test_align_mismatch_changes_sampling_and_binary_splits():
    translator = _make_translator()
    recorded = []

    async def fake_handle(prompt):
        recorded.append((len(prompt), translator._current_style, translator.temperature, translator.top_p, translator.frequency_penalty))
        if len(prompt) > 4:
            # Simulate persistent line drop on large batch
            return "\n".join(prompt[:-1])
        return "\n".join(f"译{i}" for i in range(len(prompt)))

    translator._handle_translation_request = fake_handle
    queries = [f"「台詞{i}」" for i in range(8)]
    # Initial response drops 1 line
    result = asyncio.run(translator._check_translation_quality(queries, "\n".join(queries[:-1])))

    assert len(result) == 8
    # Retry #1 must actually change sampling parameters from default (0.3, 0.3, 0.1)
    assert recorded[0][0] == 8
    assert recorded[0][1] == "normal"
    assert recorded[0][2:] != (0.3, 0.3, 0.1)
    # Then binary split into 4 + 4 (only 2 more calls, not 8 single-line calls!)
    assert [r[0] for r in recorded] == [8, 4, 4]


def test_repeat_degeneration_escalates_params_before_split():
    translator = _make_translator()
    recorded = []

    async def fake_handle(prompt):
        recorded.append((translator._current_style, translator.temperature, translator.frequency_penalty))
        if translator._current_style == "aggressive":
            return "「正常译文」\n「第二句」"
        return "「啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊」\n「第二句」"

    translator._handle_translation_request = fake_handle
    queries = ["「原文一」", "「原文二」"]
    bad_resp = "「啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊啊」\n「第二句」"
    result = asyncio.run(translator._check_translation_quality(queries, bad_resp))

    assert result == ["「正常译文」", "「第二句」"]
    assert len(recorded) == 2
    assert recorded[0][0] == "normal"
    assert recorded[1][0] == "aggressive"
    assert recorded[1][2] > recorded[0][2] > 0.1


@pytest.mark.parametrize('reason, first, followups', [
    ('length', '春天', ['春天', '秋天']),
    ('stop', '春天', ['春天\n秋天']),
    ('length', '春天\n秋天', []),
])
def test_length_only_skips_retry_on_mismatch(reason, first, followups, caplog):
    translator = _make_translator()
    replies = [ChatCompletion(
        id='test', created=0, model='sakura', object='chat.completion',
        choices=[{'index': 0, 'finish_reason': reason if i == 0 else 'stop',
                  'message': {'role': 'assistant', 'content': text}}],
        usage={'prompt_tokens': 1458, 'completion_tokens': 590, 'total_tokens': 2048},
    ) for i, text in enumerate([first, *followups])]
    with patch('manga_translator.translators.sakura.openai.AsyncOpenAI') as client, \
            caplog.at_level(logging.INFO, logger=__name__):
        create = AsyncMock(side_effect=replies)
        client.return_value.__aenter__.return_value.chat.completions.create = create
        result = asyncio.run(translator._translate('JPN', 'CHS', ['春', '秋']))
    assert result == ['春天', '秋天']
    assert create.await_count == len(replies)
    assert f'finish_reason={reason} prompt_tokens=1458 completion_tokens=590' in caplog.text
    assert not translator._fallback_reasons


def test_request_disables_openai_sdk_internal_retries():
    translator = SakuraTranslator()
    response = ChatCompletion(
        id="test", created=0, model="sakura", object="chat.completion",
        choices=[{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "「测试」"}}],
    )
    init_kwargs = {}

    class Client:
        def __init__(self, **kwargs):
            init_kwargs.update(kwargs)
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=response)))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    with patch("manga_translator.translators.sakura.openai.AsyncOpenAI", Client):
        out = asyncio.run(translator._request_translation(["「テスト」"]))

    assert out == "「测试」"
    assert init_kwargs.get("max_retries") == 0


def test_repeat_threshold_exact_and_fast_on_long_repetitive_input():
    translator = _make_translator()
    # Multi-segment & overlapping patterns
    assert translator._compute_repeat_threshold(["「" + "あ" * 20 + "ゴ" * 100 + "」"]) == 105
    assert translator._compute_repeat_threshold(["「" + "ザワ" * 30 + "」"]) == 35
    assert translator._compute_repeat_threshold(["「" + "aab" * 20 + "a" + "aba" * 30 + "」"]) == 55
    # Long repetitive OCR text must not trigger O(L^3) blowup in threshold OR response validation
    long_sfx = "「" + "ゴ" * 1000 + "」"
    long_resp = "「" + "轰" * 1000 + "」"
    t0 = time.perf_counter()
    threshold = translator._compute_repeat_threshold([long_sfx])
    assert threshold == 1005
    assert asyncio.run(translator._check_translation_quality([long_sfx, "「大丈夫か！」"], long_resp + "\n「没事吧！」")) == [
        long_resp,
        "「没事吧！」",
    ]
    assert time.perf_counter() - t0 < 0.2
    # Degeneration exceeding the raised threshold is still detected quickly
    t_deg = time.perf_counter()
    assert translator._detect_repeats("「" + "轰" * 1006 + "」", threshold) is True
    assert time.perf_counter() - t_deg < 0.2
    # Long non-repetitive text stays fast and returns default threshold
    non_rep = "「" + "".join(chr(0x4E00 + i) for i in range(1000)) + "」"
    t1 = time.perf_counter()
    assert translator._compute_repeat_threshold([non_rep]) == 20
    assert asyncio.run(translator._check_translation_quality([non_rep], non_rep)) == [non_rep]
    assert time.perf_counter() - t1 < 0.2


@pytest.mark.parametrize('count', [1, 2, 8, 16])
@pytest.mark.parametrize('response', ['译', '啊' * 25])
def test_persistent_failure_has_shared_request_limit(count, response):
    translator = _make_translator()
    calls = []

    async def fake_handle(prompt):
        calls.append(prompt)
        return response

    translator._handle_translation_request = fake_handle
    queries = [f'原文{i}' for i in range(count)]
    for _ in range(2):
        before = len(calls)
        output = asyncio.run(translator._translate('JPN', 'CHS', queries))
        assert len(output) == count
        assert len(calls) - before <= count + translator._RETRY_ATTEMPTS + 1
        if response == '译':
            assert all(value in ('译', source) for value, source in zip(output, queries))
        else:
            assert output == queries
    if count == 1:
        assert len(calls) == 2  # One initial request per batch, no singleton resend.


def test_split_budget_preserves_completed_results_and_remaining_indices():
    translator = _make_translator()
    translator._handle_translation_request = AsyncMock(return_value='「译甲」\n「译乙」')
    queries = ['「甲」', '「乙」', '「丙」', '「丁」']
    budget = _QualityRequestBudget(1)
    output = asyncio.run(translator._split_and_translate(queries, budget))
    assert output == ['「译甲」', '「译乙」', '「丙」', '「丁」']
    assert translator._handle_translation_request.await_count == 1
    assert budget.remaining == 0


def test_api_fallback_is_visible_on_page_without_discarding_source(caplog, monkeypatch):
    # Earlier init_logging calls can install application-only filters on pytest's handler.
    monkeypatch.setattr(caplog.handler, 'filters', [])
    translator = _make_translator()
    translator._request_translation = AsyncMock(side_effect=openai.APIConnectionError(
        request=httpx.Request('POST', 'http://test/v1')))
    ctx = Context()
    ctx.image_name = 'page.png'
    output = asyncio.run(translator.translate('JPN', 'CHS', ['テスト'], ctx=ctx))
    assert output == ['テスト']
    assert 'API 请求失败' in ctx.translation_warning
    assert 'page.png' in caplog.text
    assert translator._request_translation.await_count == 3
    assert not ctx.translation_error


def test_quality_fallback_is_visible_but_identical_success_is_not_flagged():
    translator = _make_translator()
    translator._handle_translation_request = AsyncMock(return_value='啊' * 25)
    ctx = Context()
    ctx.image_name = 'quality.png'
    queries = [f'原文{i}' for i in range(16)]
    assert asyncio.run(translator._translate('JPN', 'CHS', queries, ctx)) == queries
    assert '单行质量检查失败' in ctx.translation_warning
    assert '质量请求预算耗尽' in ctx.translation_warning

    translator._handle_translation_request = AsyncMock(return_value='「テスト」')
    success = Context()
    assert asyncio.run(translator._translate('JPN', 'CHS', ['テスト'], success)) == ['テスト']
    assert not success.translation_warning
