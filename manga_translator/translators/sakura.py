import os
import re

try:
    import openai
except ImportError:
    openai = None
import asyncio
import logging
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .common import CommonTranslator, validate_openai_response
from .keys import SAKURA_API_BASE, SAKURA_DICT_PATH


class SakuraDict():
    def __init__(self, path: str, logger: logging.Logger) -> None:
        self.logger = logger
        self.dict_str = ""
        self.path = path if path and str(path).strip() else ""
        if not self.path:
            return
        if not os.path.exists(path):
            self.logger.warning(f"字典文件不存在: {path}")
            return
        self.dict_str = self.get_dict_from_file(path)

    def load_galtransl_dic(self, dic_path: str):
        """
        载入Galtransl词典。
        """

        with open(dic_path, encoding="utf8") as f:
            dic_lines = f.readlines()
        if len(dic_lines) == 0:
            return
        dic_path = os.path.abspath(dic_path)
        dic_name = os.path.basename(dic_path)
        normalDic_count = 0

        gpt_dict = []
        for line in dic_lines:
            if line.startswith("\n"):
                continue
            elif line.startswith("\\\\") or line.startswith("//"):  # 注释行跳过
                continue

            # 四个空格换成Tab
            line = line.replace("    ", "\t")

            sp = line.rstrip("\r\n").split("\t")  # 去多余换行符，Tab分割
            len_sp = len(sp)

            if len_sp < 2:  # 至少是2个元素
                continue

            src = sp[0]
            dst = sp[1]
            info = sp[2] if len_sp > 2 else None
            gpt_dict.append({"src": src, "dst": dst, "info": info})
            normalDic_count += 1

        gpt_dict_text_list = []
        for gpt in gpt_dict:
            src = gpt['src']
            dst = gpt['dst']
            info = gpt['info'] if "info" in gpt.keys() else None
            if info:
                single = f"{src}->{dst} #{info}"
            else:
                single = f"{src}->{dst}"
            gpt_dict_text_list.append(single)

        gpt_dict_raw_text = "\n".join(gpt_dict_text_list)
        self.dict_str = gpt_dict_raw_text
        self.logger.info(
            f"载入 Galtransl 字典: {dic_name} {normalDic_count}普通词条"
        )

    def load_sakura_dict(self, dic_path: str):
        """
        直接载入标准的Sakura字典。
        """

        with open(dic_path, encoding="utf8") as f:
            dic_lines = f.readlines()

        if len(dic_lines) == 0:
            return
        dic_path = os.path.abspath(dic_path)
        dic_name = os.path.basename(dic_path)
        normalDic_count = 0

        gpt_dict_text_list = []
        for line in dic_lines:
            if line.startswith("\n"):
                continue
            elif line.startswith("\\\\") or line.startswith("//"):  # 注释行跳过
                continue

            sp = line.rstrip("\r\n").split("->")  # 去多余换行符，->分割
            len_sp = len(sp)

            if len_sp < 2:  # 至少是2个元素
                continue

            src = sp[0]
            dst_info = sp[1].split("#")  # 使用#分割目标和信息
            dst = dst_info[0].strip()
            info = dst_info[1].strip() if len(dst_info) > 1 else None
            if info:
                single = f"{src}->{dst} #{info}"
            else:
                single = f"{src}->{dst}"
            gpt_dict_text_list.append(single)
            normalDic_count += 1

        gpt_dict_raw_text = "\n".join(gpt_dict_text_list)
        self.dict_str = gpt_dict_raw_text
        self.logger.info(
            f"载入标准Sakura字典: {dic_name} {normalDic_count}普通词条"
        )

    def detect_type(self, dic_path: str):
        """
        检测字典类型。
        """
        with open(dic_path, encoding="utf8") as f:
            dic_lines = f.readlines()
        self.logger.debug(f"检测字典类型: {dic_path}")
        if len(dic_lines) == 0:
            return "unknown"

        # 判断是否为Galtransl字典
        is_galtransl = True
        for line in dic_lines:
            if line.startswith("\n"):
                continue
            elif line.startswith("\\\\") or line.startswith("//"):
                continue

            if "\t" not in line and "    " not in line:
                is_galtransl = False
                break

        if is_galtransl:
            return "galtransl"

        # 判断是否为Sakura字典
        is_sakura = True
        for line in dic_lines:
            if line.startswith("\n"):
                continue
            elif line.startswith("\\\\") or line.startswith("//"):
                continue

            if "->" not in line:
                is_sakura = False
                break

        if is_sakura:
            return "sakura"

        return "unknown"

    def get_dict_str(self):
        """
        获取字典内容。
        """
        if self.dict_str == "":
            if not self.path or not os.path.exists(self.path):
                return ""
            try:
                self.dict_str = self.get_dict_from_file(self.path)
                return self.dict_str
            except Exception as e:
                self.logger.warning(f"载入字典失败: {e}")
                return ""
        return self.dict_str

    def get_dict_from_file(self, dic_path: str):
        """
        从文件载入字典。
        """
        dic_type = self.detect_type(dic_path)
        if dic_type == "galtransl":
            self.load_galtransl_dic(dic_path)
        elif dic_type == "sakura":
            self.load_sakura_dict(dic_path)
        else:
            self.logger.warning(f"未知的字典类型: {dic_path}")
        return self.dict_str


class _TruncatedMismatch(str):
    """A length-limited reply with the wrong line count, scoped to this request."""


@dataclass
class _QualityRequestBudget:
    remaining: int


class SakuraTranslator(CommonTranslator):

    _TIMEOUT = 999  # 等待服务器响应的超时时间(秒)
    _RETRY_ATTEMPTS = 3  # 请求出错时的重试次数
    _TIMEOUT_RETRY_ATTEMPTS = 3  # 请求超时时的重试次数
    _RATELIMIT_RETRY_ATTEMPTS = 3  # 请求被限速时的重试次数
    _REPEAT_DETECT_THRESHOLD = 20  # 重复检测的阈值

    _CHAT_SYSTEM_TEMPLATE = (
        '你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，并联系上下文正确使用人称代词，注意不要擅自添加原文中没有的代词，也不要擅自增加或减少换行。'
    )

    _LANGUAGE_CODE_MAP = {
        'CHS': 'Simplified Chinese',
        'JPN': 'Japanese'
    }

    def __init__(self):
        super().__init__()
        if "/v1" not in SAKURA_API_BASE:
            self.api_base = SAKURA_API_BASE + "/v1"
        else:
            self.api_base = SAKURA_API_BASE
        self.temperature = 0.3
        self.top_p = 0.3
        self.frequency_penalty = 0.1
        self._current_style = "default"
        self._emoji_pattern = re.compile(r'[\U00010000-\U0010ffff]')
        self._heart_pattern = re.compile(r'❤')
        self.sakura_dict = SakuraDict(self.get_dict_path(), self.logger)

    def get_dict_path(self):
        return SAKURA_DICT_PATH

    def detect_and_caculate_repeats(self, s: str, threshold: int = _REPEAT_DETECT_THRESHOLD, remove_all=True) -> Tuple[bool, str, int, str]:
        """
        检测文本中是否存在重复模式,并计算重复次数。
        返回值: (是否重复, 去除重复后的文本, 重复次数, 重复模式)
        """
        repeated = False
        max_count = 0
        max_pattern = ""
        counts = []
        for pattern_length in range(1, len(s) // 2 + 1):
            i = 0
            while i < len(s) - pattern_length:
                pattern = s[i:i + pattern_length]
                count = 1
                j = i + pattern_length
                while j <= len(s) - pattern_length:
                    if s[j:j + pattern_length] == pattern:
                        count += 1
                        j += pattern_length
                    else:
                        break
                counts.append(count)
                if count > max_count:
                    max_count = count
                    max_pattern = pattern
                if count >= threshold:
                    self.logger.warning(f"检测到重复模式: {pattern}，重复次数: {count}")
                    repeated = True
                    max_count = count
                    max_pattern = pattern
                    if remove_all:
                        s = s[:i + pattern_length] + s[j:]
                    break
                i += 1
            if repeated:
                break

        # 计算重复次数的众数
        if counts:
            mode_count = max(set(counts), key=counts.count)
        else:
            mode_count = 0

        # 根据默认阈值和众数计算实际阈值
        actual_threshold = max(threshold, mode_count)

        return repeated, s, max_count, max_pattern, actual_threshold

    @staticmethod
    def enlarge_small_kana(text, ignore=''):
        """将小写平假名或片假名转换为普通大小

        参数
        ----------
        text : str
            全角平假名或片假名字符串。
        ignore : str, 可选
            转换时要忽略的字符。

        返回
        ------
        str
            平假名或片假名字符串，小写假名已转换为大写

        示例
        --------
        >>> print(enlarge_small_kana('さくらきょうこ'))
        さくらきようこ
        >>> print(enlarge_small_kana('キュゥべえ'))
        キユウべえ
        """
        SMALL_KANA = list('ぁぃぅぇぉゃゅょっァィゥェォヵヶャュョッ')
        SMALL_KANA_NORMALIZED = list('あいうえおやゆよつアイウエオカケヤユヨツ')
        SMALL_KANA2BIG_KANA = dict(zip(map(ord, SMALL_KANA), SMALL_KANA_NORMALIZED))

        def _exclude_ignorechar(ignore, conv_map):
            for character in map(ord, ignore):
                del conv_map[character]
            return conv_map

        def _convert(text, conv_map):
            return text.translate(conv_map)

        def _translate(text, ignore, conv_map):
            if ignore:
                _conv_map = _exclude_ignorechar(ignore, conv_map.copy())
                return _convert(text, _conv_map)
            return _convert(text, conv_map)

        return _translate(text, ignore, SMALL_KANA2BIG_KANA)

    def _format_prompt_log(self, prompt: str) -> str:
        """
        格式化日志输出的提示文本。
        """
        gpt_dict_raw_text = self.sakura_dict.get_dict_str()
        if gpt_dict_raw_text:
            return '\n'.join([
                'System:',
                self._CHAT_SYSTEM_TEMPLATE,
                'User:',
                "根据以下术语表：",
                gpt_dict_raw_text,
                "将下面的日文文本根据上述术语表的对应关系和注释翻译成中文：",
                prompt,
            ])
        return '\n'.join([
            'System:',
            self._CHAT_SYSTEM_TEMPLATE,
            'User:',
            '将下面的日文文本翻译成中文：',
            prompt,
        ])

    def _split_text(self, text: str) -> List[str]:
        """
        将字符串按换行符分割为列表，忽略首尾多余换行与空行。
        """
        if isinstance(text, list):
            return text
        lines = text.replace('\r\n', '\n').replace('\r', '\n').strip('\n').split('\n')
        non_empty = [line for line in lines if line.strip()]
        return non_empty if non_empty else lines

    def _normalize_response_text(self, response) -> str:
        """
        将模型响应统一转换为字符串，避免日志和后续处理发生类型错误。
        """
        if response is None:
            return ""
        if isinstance(response, str):
            return response
        if isinstance(response, list):
            normalized = []
            for item in response:
                if isinstance(item, str):
                    normalized.append(item)
                elif isinstance(item, dict) and "text" in item:
                    normalized.append(str(item["text"]))
                else:
                    normalized.append(str(item))
            return "\n".join(normalized)
        return str(response)

    def _preprocess_queries(self, queries: List[str]) -> List[str]:
        """
        预处理查询文本,去除emoji与单框内换行,替换特殊字符,并添加「」标记。
        """
        queries = [re.sub(r'[\r\n]+', ' ', query).strip() for query in queries]
        queries = [self._emoji_pattern.sub('', query) for query in queries]
        queries = [self._heart_pattern.sub('♥', query) for query in queries]
        queries = [f'「{query}」' for query in queries]
        self.logger.debug(f'预处理后的查询文本：{queries}')
        return queries

    @staticmethod
    def _find_max_repeat(text: str, min_count: int, stop_at: Optional[int] = None) -> Tuple[int, str]:
        """
        按余数类线性扫描连续重复子串，动态收紧 pattern_length 上界，避免 O(L^3) 阻塞。
        """
        n = len(text)
        min_needed = max(2, min_count)
        if n < min_needed:
            return 0, ""
        best = 0
        best_pattern = ""
        p = 1
        while p <= n // max(min_needed, best + 1):
            for offset in range(p):
                prev = None
                run = 0
                for pos in range(offset, n - p + 1, p):
                    chunk = text[pos:pos + p]
                    if chunk == prev:
                        run += 1
                    else:
                        prev = chunk
                        run = 1
                    if run > best:
                        best = run
                        best_pattern = chunk
                        if stop_at is not None and best >= stop_at:
                            return best, best_pattern
            p += 1
        return best, best_pattern

    @classmethod
    def _max_input_repeat_count(cls, text: str) -> int:
        """
        计算原文中可能影响退化阈值的最大连续重复次数（<=15 不会抬高 max(20, input_max + 5)）。
        """
        best, _ = cls._find_max_repeat(text, max(2, cls._REPEAT_DETECT_THRESHOLD - 4))
        return best

    def _compute_repeat_threshold(self, queries: List[str]) -> int:
        """
        根据原文单行重复与连续相同行数计算退化判定阈值，避免如实翻译长重复拟声词被误判。
        """
        line_max = max((self._max_input_repeat_count(q) for q in queries), default=0)
        max_consec_lines = 0
        run = 0
        prev_q = None
        for q in queries:
            run = run + 1 if q == prev_q else 1
            prev_q = q
            if run > max_consec_lines:
                max_consec_lines = run
        input_max = max(line_max, max_consec_lines)
        if input_max >= self._REPEAT_DETECT_THRESHOLD:
            self.logger.warning(f'请求内容本身含有超过默认阈值{self._REPEAT_DETECT_THRESHOLD}的重复内容（最大连续重复：{input_max}）。')
        return max(self._REPEAT_DETECT_THRESHOLD, input_max + 5)

    async def _split_and_translate(self, queries: List[str], budget: _QualityRequestBudget) -> List[str]:
        """
        二分拆批深度为 O(log N)，总请求受原始批次共享预算限制。
        """
        if len(queries) <= 1:
            self.logger.warning('单行翻译质量检查失败，返回原文，不重复请求。')
            return self._source_fallback(queries, '单行质量检查失败')
        mid = len(queries) // 2
        results: List[str] = []
        for part in (queries[:mid], queries[mid:]):
            if budget.remaining <= 0:
                self.logger.warning('翻译质量请求预算已用尽，未处理子批返回原文。')
                results.extend(self._source_fallback(part, '质量请求预算耗尽'))
                continue
            self._set_gpt_style("default")
            budget.remaining -= 1
            resp = self._normalize_response_text(await self._handle_translation_request(part))
            results.extend(await self._check_translation_quality(part, resp, allow_retry=False, budget=budget))
        return results

    async def _check_translation_quality(self, queries: List[str], response: str, allow_retry: bool = True,
                                         budget: Optional[_QualityRequestBudget] = None) -> List[str]:
        """
        检查翻译结果的质量,包括重复和行数对齐问题,如果存在问题则尝试重新翻译或二分拆批。
        """
        if budget is None:
            # Match the old N single-line + retry allowance, excluding the initial request.
            budget = _QualityRequestBudget(len(queries) + self._RETRY_ATTEMPTS)

        async def _retry_translation(
            queries: List[str],
            check_func: Callable[[str], bool],
            error_message: str,
            styles: Tuple[str, ...],
        ) -> Optional[str]:
            for i, style in enumerate(styles):
                if budget.remaining <= 0:
                    return None
                self._set_gpt_style(style)
                self.logger.warning(f'{error_message} 尝试次数: {i + 1}。当前参数风格：{self._current_style}。')
                budget.remaining -= 1
                reply = await self._handle_translation_request(queries)
                if isinstance(reply, _TruncatedMismatch):
                    return None
                retry_resp = self._normalize_response_text(reply)
                if not check_func(retry_resp):
                    return retry_resp
            return None

        actual_threshold = self._compute_repeat_threshold(queries)

        if self._detect_repeats(response, actual_threshold):
            if allow_retry and len(queries) > 1:
                response = await _retry_translation(
                    queries,
                    lambda r: self._detect_repeats(r, actual_threshold),
                    f'检测到大量重复内容（当前阈值：{actual_threshold}），疑似模型退化，重新翻译。',
                    ("normal", "aggressive"),
                )
            else:
                response = None
            if response is None:
                self.logger.warning('疑似模型退化，拆批重新翻译。')
                return await self._split_and_translate(queries, budget)

        if not self._check_align(queries, response):
            if allow_retry and len(queries) > 1:
                response = await _retry_translation(
                    queries,
                    lambda r: not self._check_align(queries, r) or self._detect_repeats(r, actual_threshold),
                    '因为检测到原文与译文行数不匹配，重新翻译。',
                    ("normal",),
                )
            else:
                response = None
            if response is None:
                self.logger.warning('原文与译文行数不匹配，拆批重新翻译。')
                return await self._split_and_translate(queries, budget)

        lines = self._split_text(response)
        return self._unwrap_response_batch(queries, lines)

    @staticmethod
    def _unwrap_response_batch(queries: List[str], lines: List[str]) -> List[str]:
        """Remove one uniform model wrapper only when source quotations survive."""
        if len(lines) < 2 or len(lines) != len(queries):
            return lines
        has_plain = False
        for query, line in zip(queries, lines):
            if not (query.startswith('「') and query.endswith('」')):
                return lines
            source = query[1:-1]
            if not re.search(r'[「」『』“”"＂‘’【】]', source):
                has_plain = True
                if not re.fullmatch(r'“[^“”]+”', line):
                    return lines
            elif not (re.fullmatch(r'「[^「」『』“”"＂‘’【】]+」', source)
                      and re.fullmatch(r'““[^“”]+””', line)):
                return lines
        return [line[1:-1] for line in lines] if has_plain else lines

    def _detect_repeats(self, text: str, threshold: int = _REPEAT_DETECT_THRESHOLD) -> bool:
        """
        检测文本中是否存在重复模式。
        """
        if len(text) < 2:
            return False
        if threshold <= 1:
            return True
        count, pattern = self._find_max_repeat(text, threshold, stop_at=threshold)
        if count >= threshold:
            self.logger.warning(f"检测到重复模式: {pattern}，重复次数: {count}")
            return True
        return False

    def _get_repeat_count(self, text: str, threshold: int = _REPEAT_DETECT_THRESHOLD) -> bool:
        """
        计算文本中重复模式的次数。
        """
        is_repeated, text, count, pattern, actual_threshold = self.detect_and_caculate_repeats(text, threshold, remove_all=False)
        return count

    def _check_align(self, queries: List[str], response: str) -> bool:
        """
        检查原始文本和翻译结果的行数是否对齐。
        """
        translations = self._split_text(response)
        is_aligned = len(queries) == len(translations)
        if not is_aligned:
            self.logger.warning(f"行数不匹配 - 原文行数: {len(queries)}，译文行数： {len(translations)}")
        return is_aligned

    async def _translate_single_lines(self, queries: List[str]) -> List[str]:
        """
        逐行翻译查询文本。
        """
        translations = []
        for query in queries:
            response = self._normalize_response_text(await self._handle_translation_request(query)).strip()
            threshold = max(self._REPEAT_DETECT_THRESHOLD, self._max_input_repeat_count(query) + 5)
            if self._detect_repeats(response, threshold):
                self.logger.warning(f"单行翻译结果存在重复内容: {response}，返回原文。")
                translations.extend(self._source_fallback([query], '单行质量检查失败'))
            else:
                translations.append(response)
        return translations

    @staticmethod
    def _remove_prompt_quotes(text: str, query: str) -> str:
        source = query[1:-1]
        if '「' not in source or '」' not in source:
            return text.strip('「」')

        # Strip only the enclosing prompt pair, preserving 「first」「second」.
        # A model can also omit one side of the wrapper.
        def balanced(value: str) -> bool:
            depth = 0
            for char in value:
                depth += (char == '「') - (char == '」')
                if depth < 0:
                    return False
            return depth == 0

        if text.startswith('「') and text.endswith('」') and balanced(text[1:-1]):
            return text[1:-1]
        if text.endswith('」') and balanced(text[:-1]):
            return text[:-1]
        if text.startswith('「') and balanced(text[1:]):
            return text[1:]
        return text

    def _source_fallback(self, queries: List[str], reason: str) -> List[str]:
        if not hasattr(self, '_fallback_reasons'):
            self._fallback_reasons = set()
        self._fallback_reasons.add(reason)
        return queries

    async def _translate(self, from_lang: str, to_lang: str, queries: List[str], ctx=None) -> List[str]:
        self._fallback_reasons = set()
        self.logger.debug(f'Temperature: {self.temperature}, TopP: {self.top_p}')
        self.logger.debug(f'原文： {queries}')
        text_prompt = '\n'.join(queries)
        self.logger.debug('-- Sakura Prompt --\n' + self._format_prompt_log(text_prompt) + '\n\n')

        # 预处理查询文本
        queries = self._preprocess_queries(queries)

        # 发送翻译请求
        reply = await self._handle_translation_request(queries)
        response = self._normalize_response_text(reply)
        self.logger.debug(f'-- Sakura Response --\n{response}\n\n')

        # 检查翻译结果是否存在重复或行数不匹配的问题
        translations = await self._check_translation_quality(
            queries, response, allow_retry=not isinstance(reply, _TruncatedMismatch))

        if self._fallback_reasons:
            warning = 'Sakura 翻译未完全成功，部分内容返回原文：' + '、'.join(sorted(self._fallback_reasons))
            if ctx is not None:
                ctx.translation_warning = warning
            self.logger.warning(f'{getattr(ctx, "image_name", "未知页面")}: {warning}')
        return [self._remove_prompt_quotes(text, query)
                for text, query in zip(translations, queries)]

    async def _handle_translation_request(self, prompt) -> str:
        """
        处理翻译请求,包括错误处理和重试逻辑。
        """
        ratelimit_attempt = 0
        server_error_attempt = 0
        timeout_attempt = 0
        while True:
            try:
                request_task = asyncio.create_task(self._request_translation(prompt))
                response = await asyncio.wait_for(request_task, timeout=self._TIMEOUT)
                break
            except asyncio.TimeoutError:
                timeout_attempt += 1
                if timeout_attempt >= self._TIMEOUT_RETRY_ATTEMPTS:
                    raise Exception('Sakura超时。')
                self.logger.warning(f'Sakura因超时而进行重试。尝试次数： {timeout_attempt}')
            except openai.RateLimitError:
                ratelimit_attempt += 1
                if ratelimit_attempt >= self._RATELIMIT_RETRY_ATTEMPTS:
                    raise
                self.logger.warning(f'Sakura因被限速而进行重试。尝试次数： {ratelimit_attempt}')
                await asyncio.sleep(2)
            except (openai.APIError, openai.APIConnectionError) as e:
                server_error_attempt += 1
                if server_error_attempt >= self._RETRY_ATTEMPTS:
                    self.logger.error(f'Sakura API请求失败。错误信息： {e}')
                    if isinstance(prompt, list):
                        return "\n".join(self._source_fallback(prompt, 'API 请求失败'))
                    return self._source_fallback([str(prompt)], 'API 请求失败')[0]
                self.logger.warning(f'Sakura因服务器错误而进行重试。尝试次数： {server_error_attempt}，错误信息： {e}')

        return response

    async def _request_translation(self, input_text_list) -> str:
        """
        向Sakura API发送翻译请求。
        """
        if isinstance(input_text_list, list):
            raw_text = "\n".join(input_text_list)
        else:
            raw_text = input_text_list
        raw_lenth = len(raw_text)
        max_lenth = 512
        max_token_num = max(raw_lenth*2, max_lenth)
        extra_query = {
            'do_sample': False,
            'num_beams': 1,
            'repetition_penalty': 1.0,
        }
        gpt_dict_raw_text = self.sakura_dict.get_dict_str()
        self.logger.debug(f"Sakura Dict: {gpt_dict_raw_text}")
        if gpt_dict_raw_text:
            user_prompt = f"根据以下术语表：\n{gpt_dict_raw_text}\n将下面的日文文本根据上述术语表的对应关系和注释翻译成中文：\n{raw_text}"
        else:
            user_prompt = f"将下面的日文文本翻译成中文：\n{raw_text}"
        messages = [
            {
                "role": "system",
                "content": f"{self._CHAT_SYSTEM_TEMPLATE}"
            },
            {
                "role": "user",
                "content": user_prompt
            }
        ]
        # The cached translator can outlive the pipeline worker's event loop.
        # Disable SDK-level retries so _handle_translation_request is the single retry owner.
        async with openai.AsyncOpenAI(base_url=self.api_base, api_key="sk-114514", max_retries=0) as client:
            response = await client.chat.completions.create(
                model="sukinishiro",
                messages=messages,
                temperature=self.temperature,
                top_p=self.top_p,
                max_tokens=max_token_num,
                frequency_penalty=self.frequency_penalty,
                seed=-1,
                extra_query=extra_query,
            )
        
        # 验证响应对象是否有效
        validate_openai_response(response, self.logger)
        
        # 提取并返回响应文本
        choice = response.choices[0]
        text = getattr(choice, 'text', None) or choice.message.content
        reason = getattr(choice, 'finish_reason', None)
        usage = getattr(response, 'usage', None)
        self.logger.info(
            "Sakura finish_reason=%s prompt_tokens=%s completion_tokens=%s max_tokens=%s",
            reason, getattr(usage, 'prompt_tokens', None),
            getattr(usage, 'completion_tokens', None), max_token_num)
        if reason == 'length' and isinstance(input_text_list, list):
            lines = self._split_text(self._normalize_response_text(text))
            if len(lines) != len(input_text_list):
                return _TruncatedMismatch(text)
        return text

    def _set_gpt_style(self, style_name: str):
        """
        设置GPT的生成风格。
        """
        if self._current_style == style_name:
            return
        self._current_style = style_name
        if style_name == "default":
            temperature, top_p = 0.3, 0.3
            frequency_penalty = 0.1
        elif style_name == "precise":
            temperature, top_p = 0.1, 0.3
            frequency_penalty = 0.05
        elif style_name == "normal":
            temperature, top_p = 0.45, 0.6
            frequency_penalty = 0.25
        elif style_name == "aggressive":
            temperature, top_p = 0.6, 0.75
            frequency_penalty = 0.45
        else:
            return

        self.temperature = temperature
        self.top_p = top_p
        self.frequency_penalty = frequency_penalty
