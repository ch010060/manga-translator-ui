# SakuraLLM 翻譯重送與狀聲詞誤翻修正紀錄

> 分支：`debug/sakura-retry-fix`（base：`main` @ `ea12937`，程式修正 commit：`573538a`）
> 範圍：[manga_translator/translators/sakura.py](../../manga_translator/translators/sakura.py) 與 [tests/test_sakura_retry_policy.py](../../tests/test_sakura_retry_policy.py)
> 驗證環境：Mac 本機 `llama-server`（`sakura-14b-qwen2.5-v1.0-q4km.gguf`，`-ngl 999 -c 8192`，`n_slots=4`）；Windows 完整環境與真實圖片 OCR 端到端驗收待執行。

## TL;DR

透過真實 `llama-server` runtime 實測，確認 SakuraLLM 多個反覆重送來源位於 `SakuraTranslator` 品質重試鏈與 HTTP 雙重重試，並額外抓到 `enlarge_small_kana` 導致日文狀聲詞大面積誤翻。修正後，11 類漫畫場景共 160 筆實測全部一次對齊完成（**11/11 頁、0 次重送**），原有重送爆炸案例（38 次、26 次、7 次）皆收斂至 1～2 次。

## 實證根因（修改前）

| # | 問題 | 位置 | 實測現象 |
|---|---|---|---|
| 1 | `_set_gpt_style` 空轉＋重試參數鎖死 | `sakura.py` `__init__` / `_set_gpt_style` | 初始化即設 `_current_style="precise"`，Retry #1 呼叫 `_set_gpt_style("precise")` 直接 `return` 原參數空轉；Retry #2/#3 仍鎖死 `T=0.3, P=0.3`，行數錯位連續失敗後炸成 `1 + 3 + N` 逐行請求 |
| 2 | 重複閾值誤判長狀聲詞／跨行重複 | `detect_and_caculate_repeats` / `_check_translation_quality` | 原文 `ゴ×25` 正常翻成 `轰×25` 時因 `25 >= 25` 誤判退化；`_get_repeat_count` 未超閾值時回傳 `1` 而非真實最大值；跨行重複未計入閾值 |
| 3 | 換行對齊過脆 | `_preprocess_queries` / `_split_text` / `_request_translation` | 單框內嵌 `\n` 未清理、回覆首尾換行／空行未忽略、`user_prompt` 首行無 `\n` 不對稱 |
| 4 | OpenAI SDK 隱性雙重重試 | `_request_translation` | `AsyncOpenAI` 未設 `max_retries=0`（SDK 預設 2 次 = 3 次 HTTP），疊加外層 `_RETRY_ATTEMPTS=3`，503 錯誤單次發出 **9 個 HTTP POST** |
| 5 | 小假名強制放大破壞狀聲詞 | `_preprocess_queries` (`enlarge_small_kana`) | `ガチャッ→ガチヤツ` 翻成「真的假的？」、`ドキッ→ドキツ` 翻成「好冷淡。」、`あっ…→あつ…` 翻成「好热……」 |

## 本次最小修正

1. **修正風格初始化與重試參數**：`__init__` 改為 `_current_style="default"`（`T=0.3, P=0.3, FP=0.1`）；`normal`（`0.45 / 0.6 / 0.25`）與 `aggressive`（`0.6 / 0.75 / 0.45`）真正改變取樣。
2. **二分拆批（`_split_and_translate`）取代逐行退化**：行數不匹配改為重試 1 次後二分拆批；重複退化重試 `normal → aggressive` 後仍未解再二分拆批。遞迴深度為 O(log N)，總請求為 O(N)。
3. **修正重複計數與閾值（`_compute_repeat_threshold`）**：`detect_and_caculate_repeats` 回傳真實 `max_count`；閾值取 `max(20, max(單行最大重複, 連續相同行數) + 5)`。
4. **換行容錯與停止放大假名**：`_preprocess_queries` 壓平單框內 `\r`/`\n` 並移除 `enlarge_small_kana` 呼叫（保留靜態方法不刪）；`_split_text` 正規化並忽略首尾換行與空行；`user_prompt` 補上 `\n{raw_text}`。
5. **單一重試所有權**：`openai.AsyncOpenAI(..., max_retries=0)`。

## 實測數據（Mac 本機 `llama-server`，Sakura-14B Q4_K_M）

### 問題案例前後對照

| 案例 | 修復前（請求數 / 耗時） | 修復後（請求數 / 耗時） | 備註 |
|---|---:|---:|---|
| 單框內嵌換行（3 框） | 7 calls / 5.65s | **1 call / 1.58s** | 0 重送 |
| 長重複狀聲詞（16 框，含 `ゴ×25`、`ド×23`） | 3 calls / 22.22s | **1 call / 7.16s** | 如實輸出 `轰×25`，0 誤判 |
| 高密度混合批次（34 框） | 38 calls / 44.61s | **1 call / 10.03s** | `ガチャッ`：「正港的。」→「喀恰」 |
| 22 格重複 `ドキッ` | 26 calls / 27.41s | **2 calls / 9.73s** | Retry #1 即對齊；「好冷淡。」→「怦通。」 |
| HTTP 503 模擬（mock server） | 9 HTTP POSTs | **3 HTTP POSTs** | 符合 `_RETRY_ATTEMPTS=3` |

### 11 類漫畫場景 160 筆回歸實測（修復後）

涵蓋校園日常、熱血戰鬥、戀愛傲嬌、懸疑推理、異世界古風、職場敬語、恐怖驚悚、親密同人喘息狀聲詞、運動實況、OCR 極端符號（單假名／emoji／內嵌換行／`ゴ×25`）與 30 框大頁壓測：

- **總請求數**：11 / 11（**0 頁重送**）
- **對齊成功率**：160 / 160（100%），總耗時 64.93s（0.406s / 筆）
- **異常掃描**：空輸出 0、外層 `「」` 洩漏 0、未翻假名 0

## 刻意不做（待 Windows 實測後再評估）

- **`cli.attempts` 連動**：Sakura 目前仍固定 `_RETRY_ATTEMPTS=3`，不額外引入設定面變更。
- **`dict/sakura_dict.txt` 預設內容**：倉內預設範例仍含 9 條「路人女主」詞條，每次請求都會帶入 prompt；屬使用者設定檔範疇，本次不改動（建議實戰時自行清空或替換為目標作品詞典）。
- **外層重送來源**：若 Windows 實測 log 仍見大量重送，需先確認 `examples/config.json` 是否開啟 `enable_post_translation_check` 或 `llama-server` 並發 slot 過載，再依 log 決定是否處理。

## Windows 合入前驗收清單

```powershell
# 1. 單元測試（完整環境，無 stub）
python -m pytest tests\test_sakura_repeats.py tests\test_sakura_client_lifecycle.py tests\test_sakura_retry_policy.py -v
```

- [ ] 單元測試全數通過（預期 13 passed）。
- [ ] 用 Batch Console 跑 1～2 本真實漫畫（含大量狀聲詞），檢查 `result\batch_logs\*.log` 中 `行数不匹配`、`检测到大量重复内容`、`拆批重新翻译` 頻率。
- [ ] 目視抽檢譯文品質，確認停用 `enlarge_small_kana` 在真實 OCR 輸出下無負面回歸。

## Windows 請求預算補強（2026-12-03）

- 每次 `_translate` 的初次請求、品質重試與所有拆批，共用最多 **N + 4 次邏輯翻譯請求**（N 為原始批次框數），不因遞迴子批重設預算。
- 單筆品質檢查失敗不再重新請求；預算耗盡時保留已完成譯文，未完成部分依原索引返回原文並記錄警告。這保證收斂與筆數對齊，不代表全部已成功翻譯。
- 此上限不等於 HTTP POST 上限：`_handle_translation_request` 仍有連線／伺服器／限速／逾時重試，`CommonTranslator` 的外層無效譯文重跑亦另計。
- Windows 完整環境回歸測試：**23 passed**，涵蓋 1／2／8／16 框、持續錯位／重複退化、預算重設與保留部分完成結果。

| 16 框持續失敗模擬 | 原 main | PR 補強前 | 補強後 |
|---|---:|---:|---:|
| 每次只回單行 | 20 | 32 | 20 |
| 每次回傳重複退化內容 | 20 | 49 | 20 |

本地 HTTP 503 server 驗證維持 3 次 POST（原 main 為 9 次），耗盡後仍採既有返回原文行為。

從原始單本 log 擷取 7 組共 103 框，以相同 Windows Sakura server 重播：原 main 共 40 次請求／29.618 秒，補強版共 10 次／7.895 秒，全部筆數對齊且沒有空輸出。每組只測一輪、模型非固定種子，不能將此數字視為保證加速；這是翻譯層重播，未重新跑整本 OCR／修補／渲染或完成人工譯文品質驗收。

## Rollback

```bash
git checkout main -- manga_translator/translators/sakura.py
```
