# manga-translator-ui 效能優化 scratchpad

## 上游 commit 候選追蹤（2026-12-04）

本節為使用者同意保留的盤點結果，不代表已批准合併。只追蹤「優先納入」與「值得短測」；一列為功能組，可能包含多筆 commit。先前僅四項的篩選過度綁定預設配置，以下擴大保留其他支援模式的有效修正。舊章節的 Mac 數字不是本次 Windows baseline 收益。

- 本地基準：`main@1a01a6d2ce4ec725b1befb8717671f7682d2a074`。
- 上游：`https://github.com/hgmzhn/manga-translator-ui`，固定快照 `c513ab17d48a78aa4071355a59b09e8d08bd5782`，本地參照 `audit-upstream/main`。更新盤點時先記錄新的兩端 SHA。
- 範圍：圖片處理、OCR、偵測、inpaint、有效排程及流程正確性；不列純原生介面、API server、排版文案或依賴版本變更。OCR／翻譯 client 的真實錯誤不等同 API server 改動。
- 最新狀態：已進行部分實際GPU／CPU模型及檔案I/O驗證，僅保留已證實有效的P01／P02／P03／T09試改；逐項結論見執行紀錄。未合併。正確性改善不等同加速。
- 保留本地 bounded inflight、取消、lane 分配、長頁優先、最大高度 3000、OCR host-copy 與 GC 等既有修正；不可整檔覆蓋或整包 cherry-pick 混合 UI 的 commit。

### 優先納入

| ID | 功能組／上游 commit | 已確認證據與價值 | 適用條件／移植邊界 | 狀態／下一步 |
|---|---|---|---|---|
| P01 | 保存失敗狀態 `92ceff0b` | HEAD 寫檔回傳 False，但 no-overwrite 分支仍可標記 success=True；控制案例已重現 | 只取保存判定：成功、已存在略過、真失敗須分開；GUI 另有檢查，不能推論所有任務均誤報 | 已通過真實I/O與管線測試；[PR #5](https://github.com/ch010060/manga-translator-ui/pull/5)審查中 |
| P02 | 並行修復遮罩更新 `2ddf42c2`＋`032600ee` | 翻譯刪除部分文字框後仍沿用舊 mask／inpaint；控制案例 redo_queue=0、render_queue=1。後續 commit 防止重做修復掛住 | 兩筆成組，只取核心；可能增加必要重做成本，收益為避免多擦除 | 已通過時序測試及CUDA修復短測；[PR #5](https://github.com/ch010060/manga-translator-ui/pull/5)審查中 |
| P03 | 透明輸入正規化 `de011519` | LA 透明黑像素在 HEAD 成黑底且丟 alpha；上游保留 alpha 並以白底正規化。RGBA／RGB 對照正常 | 只取 image_modes helper 與核心載入／保存呼叫，避免整包 UI 改動 | 已通過真實PNG／JPEG讀寫及透明度驗證；[PR #5](https://github.com/ch010060/manga-translator-ui/pull/5)審查中 |
| P04 | 非 48px OCR 輔助模型 `452c5c0c`＋`5637afbd`＋`acdf38f1` | **2026-12-04實測更正：先前標準TransformerEncoderLayer控制案例不成立**；真實OCR會覆寫encoder.forward，CUDA舊方法能正常執行，沒有重現崩潰 | tensor beam在單crop較快且文字相同，但單次非配對暖機不能作速度結論；完整mOCR／Paddle路徑未測 | 已撤回本次P04試改；取消優先修崩潰建議，後續僅作條件式效能候選 |

### 值得短測

| ID | 功能組／上游 commit | 已確認價值／證據 | 限制與驗證重點 | 狀態 |
|---|---|---|---|---|
| T01 | 小字合併 `7780a2d3` | 正文20px＋ruby5px 控制案例由強制合併變各自保留，沒有丟字 | 會改變分組語意；驗振假名、正文及閱讀順序 | 短測無可見收益，已撤回 |
| T02 | 氣泡遮罩生命週期 `46a130b7` | weakref 測試確認全域快取保留原圖；減少生命週期過長及重複 union | 不是已證實的錯圖／指標碰撞 bug；跨 OCR、偵測、mask、修復介面須成組。驗12本 RAM／VRAM、mask hash、耗時、取消 | 局部機制已測，完整介面未整合 |
| T03 | 氣泡邊界保護 `045aad9d` | HEAD 外擴20px；上游改0，控制案例保護面積3721→441，避免把裁掉的框外mask補回 | 現有 bubble-mask 限制啟用時適用；檢查殘字及氣泡線稿，無速度宣稱 | 品質結論不足，已撤回 |
| T04 | Paddle 長句／分批 `c933e3d7`＋`4c38bb9a` | 動態寬度修復英文長句，但真實v5 ch直排日文多漏字 | 詳見12-05實測；原上游14測試全過仍有日文退步 | 已實測，不整合現有模型路徑 |
| T05 | 純色氣泡直接填色相關組 | 合格區域直接填色，可省去該區 LaMa 運算；控制案例驗證遮罩外像素保護 | 追蹤 cfd2cbfd、d0da655e、b27787ec、bb1a3ac4、cd1300c0、8ef41de5 的相關核心；須含 bubble helper 與8ef交集修正。驗命中率、殘字、網點及總耗時 | 實測較慢，不整合 |
| T06 | 逐塊修復相關組 | 精修mask、隔離連通塊、緊密區塊合併、只回寫mask；最終函式9個無模型測試通過 | cfd2cbfd→d0da655e→b27787ec→a0186667＋fb1bc2ed。不可漏 fb1：CUDA恢復自然尺寸，bucket限ROCm。現有wholepage不直接適用；先前ROI慢約18%仍是反證 | 實測較慢，不整合 |
| T07 | 長圖接縫相關組 | 非正方形回拼、羽化及跨縫文字上下文，避免文字／mask漏失；配套generic後2個控制測試通過 | 核心5803e3ac＋d1c51ce6＋127fc6cc；另核對7bb5ced4、32e224fc、ab6f96a0邊界與記憶體修正。127單套HEAD會broadcast失敗。一般限高3000頁面不觸發；保留本地bilateral最佳化 | 跨縫點陣實測有效，漫畫長圖待驗 |
| T08 | 略過頁面後恢復上下文 | context-capable client可恢復前頁；Sakura請求不變 | 0af23432＋f750befb＋0a6aaeb5，最終92ceff0b保留並行並拆翻譯批次。HTTP／磁碟驗證通過；JSON型別防護仍缺，1→3請求 | 不整合Sakura baseline；品質／成本未驗 |
| T09 | AVIF底圖保存 `5c2ec8d9`＋helper return | 本機OpenCV4.13沒有AVIF writer，Pillow已註冊；HEAD並行保存忽略imwrite回傳 | 同取d886e350的_save_inpainted_image return一行，否則成功被判None。28623faa僅取AVIF／TIFF查找一致化子集，不需40檔重構 | 真實四格式讀寫及PNG／AVIF管線通過；[PR #5](https://github.com/ch010060/manga-translator-ui/pull/5)審查中 |
| T10 | Koharu整合偵測器完整組 | 真實GPU偵測＋OCR＋排序明顯較快，但漏掉原本可識別的車站招牌 | ec7025e7→4b94abcc→2ba1a3a7→55690c7b→bd5fcb68→ab70401f→9a9fb800→5e4b8e98→097d70f1→db60ed64→4b340007→22f81ae0；含完整子行OCR與native分鏡／氣泡配套驗證 | 已實測，保留實驗候選，不整合production |

### 持續更新規則

- 使用穩定 ID 更新同一列；狀態依序記為「待移植／待短測 → 驗證中 → 已接受／已回退」，附本地 commit／PR、測試命令與結果位置。
- 每次實測記錄模型、裝置、設定、書／頁數、輸入樣本、暖機、前後秒數、輸出品質與峰值記憶體；未測填「未測」，不用推估數字補表。
- 正確性修復須先有失敗案例，再確認修復後通過；效能項只有在相同設定比較且品質可接受時才接受。退步、漏字、擦壞線稿、取消卡住或記憶體持續增長時回退。
- 本次同意的是上述14個功能組的盤點紀錄，不是整組合併授權；後續新增候選需補HEAD缺口、實際diff與依賴，不以標題湊數。

更新紀錄：2026-12-04，建立14組候選、現有控制案例證據、適用條件及待驗證項；尚無候選移植或實際模型效能數字。

2026-12-05續作：Ralph流程接續驗證，未重開或完成已結束的研究goal。保留使用者新增的.gitignore與Speclink／其他工具目錄，不納入本次程式commit。

- P01／P02獨立審查發現並補正：首次inpaint必須先入隊才能發布翻譯，否則快翻譯可能讓redo搶在首輪前；新確定性測試已先重現失敗。提交前保留取消與stop檢查。保存回傳False須加入failed_images，render完成數改在保存判定後發布。真實12頁I/O測試將最後一頁故意寫失敗，驗最終`batch:1:12:12:1`。
- P03補真實RGB／L tRNS透明PNG及半透明LA→JPEG；上游helper原本也漏tRNS，本地先重現失敗再補正。半透明黑色alpha128白底合成為127，RGB不透明輸出維持原值。
- 獨立架構審查：P01／P02／P03／T09核准，37項針對性測試通過。另用實際方法驗redo失敗（ignore_errors真／假）與取消，均正常。審查仍揭露既存非本輪錯誤：首輪inpaint失敗清空text_regions時，翻譯結果寫回可能使同批後續頁錯位；另案保留，不聲稱本次修復。
- Sakura實際模型滿載短測：`.omx/validation/upstream-20261205/sakura-runtime/validate_panel.py`直接驅動Batch Console、真實QProcess與WindowsJob，隔離QSettings及所有輸入／輸出。12本各1頁，3持久lane、每lane4本、batch_size1、書內管線全開、最大高度3000、現有GPU模型／Sakura8080。12／12完成、12張1440×2137輸出均重開成功、12個book_done事件、0 API連線失敗，且12頁均實際觸發過濾後重做修復。這是3個持久程序各處理4本，不是12本同時推論。
- 同一harness乾淨HEAD對照：基準38.020s，本輪39.870s（單輪約+4.9%，含程序載模與全部LLM）。此處不宣稱加速；P02付出正確性重做成本。Sakura輸出各組都有10種不同hash，不能用整頁diff直接判定畫質改善；具體少擦除證據仍為P02受控mask的3512→0與實圖pipeline的redo紀錄。JSON在`sakura-baseline/panel-runtime.json`及`sakura-runtime/{panel-runtime,comparison}.json`。
- 初次headless CLI試跑只執行一般subprocess模式，不能代表GUI持久lane；發現後中止、改用上述正式Panel harness。其摘要雖印使用者last_output_path，實際save-to-source-dir輸出已確認全部位於專用.omx測試book/result；不將這次中止run當通過證據。
- T04真實Paddle CPU補測（`.omx/validation/upstream-20261205/paddle/findings.md`）：同v5 Latin權重，8條標註2／8→8／8、CER70.75%→0%，但三圖OCR46–47ms→150–158ms。15短1長批次：只放寬輸入627–640ms／540–541MiB，動態分組110–111ms／185MiB、16／16正確。**現有v5 ch日文直排卻由4／6→2／6，多漏「け」「を」**；真實adapter＋48px色彩模型重現。簡中6／6不變。14項上游測試全過仍未攔住日文退步，因此本輪不整合。v6另20／20僅為不同模型候選，不混入此修復。權重約191MB在.omx，不能stage。
- T08更正前次靜態結論（`.omx/validation/upstream-20261205/resume/`）：中間版0a6會停用並行，但最終92ceff0b保留並行、在resume邊界拆翻譯批次；不能說最終版本一律停用書內管線。11頁真實PNG／JSON、5已完成頁，最終public translate_batch結果順序正確；context_size1的HTTP歷史為空／第2頁／第5頁，未提前注入第11頁、未重複加入。7次OpenAI＋2次Sakura loopback HTTP（固定測試回覆，非真LLM）證明Sakura有無前文請求完全相同；OpenAI恢復後1→3請求，訊息字元4089→12413。另數字型別JSON原文可引發AttributeError。故本輪不整合。
- 回歸全套的既存caplog失敗根因已確認：先前init_logging把application-only Filter掛到pytest capture handler，使測試自用logger被排除。僅在該測試用monkeypatch恢復獨立capture filters，不改production logging，保留所有fallback／頁名斷言；修正後全套及清理後回歸均已通過，見下一筆。
- 最終回歸：清理前303 tests＋75 subtests全過（91.03s），架構核准後依changed-files-only cleanup移除alpha helper不必要的catch-all，再跑303 tests＋75 subtests全過（88.43s）；`git diff --check`通過。此次沒有production依賴升級。實際manga-env：Python3.12、torch2.8.0+cu128、Transformers4.55.0、Pillow11.3.0、ORT1.20.1（含CUDA／CPU providers）。前次4.52.3紀錄不作本輪當前版本依據。
- T10隔離環境實測：`.omx/validation/upstream-20261205/koharu/`，SHA256核對186,458,372bytes權重與config；rfdetr1.7.0／Transformers5.15.0／supervision0.28.0／pyDeprecate0.7.0。嘗試supervision0.32.3時與rfdetr的pyDeprecate範圍衝突，未強制略過resolver，改用相容0.28且僅安裝專用venv。真實RTX5090，1920 BF16，兩圖共用程序、各自暖機，baseline→Koharu→Koharu→baseline；原Default＋YOLO＋MangaLens＋Kumiko＋48px對照最終Koharu＋native分鏡／氣泡＋實際OCR子行拆併排序。日文偵測362→144ms，含OCR／merge／排序1096→332ms；中文375→165ms、1044→363ms。每頁9個對話氣泡文字與順序相同、均4分鏡，但**漏掉「虹の駅」／「虹之站」招牌區域**，因此不取代預設、不納入此次PR。兩頁為同畫面的日／中文版本，不是兩個獨立畫面資料集；不是全流程LLM吞吐。記憶體是Torch行程allocated：基準約1721MiB、候選1200–1267MiB，共存模型測試reserved約2120MiB，不是整張卡總VRAM。

本輪整合範圍僅P01／P02／P03／T09。其餘保留明確失敗／未充分驗證結論；T07只完成受控超長點陣，仍不能聲稱真實漫畫長圖品質已通過。沒有把機制短測、loopback回覆或新模型smoke當作production驗收。

### 驗證執行紀錄（2026-12-04）

執行環境：Windows，`C:/Users/faker/miniconda3/envs/manga-env/python.exe -X utf8`。使用者已授權依序驗證；僅在實測有效後考慮整合／PR，不能以單元測試冒充模型實測。

| ID | 修正前／移植後證據 | 當前結論／下一步 |
|---|---|---|
| P01 | 新增`tests/test_save_outcome.py`。原始HEAD的6個真實寫檔案例2失敗／4通過：no-overwrite保存失敗卻success=True；已存在略過回傳False。最小移植三態判定，並修HQ／CONCURRENT無條件覆寫success。修後6案例及12頁真實PNG保存／重開成功；12頁中故意1頁父路徑為檔案，11成功／1真失敗，錯誤未被覆蓋。連同backpressure共17測試通過（7.22s） | 已證實保存正確性改善；不宣稱加速。模型／LLM未執行，這是實際檔案I/O＋真實管線、偵測OCR以空結果替代。待整體回歸後接受 |
| P02 | 已選擇性套用兩筆核心diff，保留本地背壓。新增6個獨立執行緒時序案例（保留0／1／2框×修復先／翻譯先）；原上游組合4過2失敗：全部過濾後舊img_inpainted未重設。追加全過濾恢復img_rgb副本後，P01＋P02＋backpressure共23通過（13.32s） | 控制測試通過，尚待真實修復模型驗證。全部過濾時最終renderer原本走img_rgb，不能把舊中間圖問題誇大為既有可見壞圖 |
| P02 實測 | `.omx/validation/upstream-20261204/p02_runtime.py`：RTX5090，LaMaLarge FP32、size2048，doc/images/0012.png縮至485×720，受控兩區mask後過濾一區。被刪區域遭改寫通道值3512→0；修後與只保留一區mask直接推論參考結果完全一致，render僅入隊一次 | 真實GPU模型正確性短測通過。推論含load首輪0.849s、重做0.089s，非前後吞吐比較；OCR／LLM以受控過濾替代。JSON及前後PNG在同目錄 |
| P03 | `tests/test_transparent_input.py`真實PNG讀寫、dump及JPEG輸出：原始實作LA／RGBA／P共3失敗，RGB通過；移植helper、load_image、save_pil_image與JPGFormat後4案例通過，與P01共11通過（5.53s） | 真實I/O改善成立；保留原本hash最佳化，沒有移植上游hash hunk。待整體回歸 |
| P04 實測 | `.omx/validation/upstream-20261204/p04_runtime.py`用現有ocr_ar_48px.ckpt實際CUDA執行舊／tensor beam，均成功輸出「露</S>」，顏色tensor有限。舊0.269s、新0.064s（單次、順序固定、非效能結論） | **否定先前崩潰推論，已還原全部P04源碼試改**。真實class會把encoder.forward改成非bound自訂函式；標準Transformer mock造成假陽性。未載入其他OCR主模型，不整合P04 |
| T01 | 真實DefaultDetector／YOLO／MangaLens／48px／LaMa FP32，兩張2137×1440圖各2輪、另暖機1頁；translator=original隔離LLM。基準2.681s/page、試改2.746s/page；4筆文字、geometry、mask、output均完全一致 | 樣本未命中有效分組改善；約2.4%差異不足歸因。**已撤回試改，不整合**；保留有ruby樣本再測的條件 |
| T02 | `t02_runtime.py`：真實MangaLens處理12個原尺寸圖陣列；8個快取原圖共73,854,720bytes（約70.4MiB）在頁面變數釋放後仍留存。每頁3次建mask累計0.251s，建1次重用0.085s，逐頁mask完全一致 | 機制改善成立，但不是完整context介面移植，也不是端到端省時；core diff多處無法直接套用。**不納入本輪PR**，避免用局部0.166秒收益支持17檔介面改造 |
| T03 | 同T01樣本與設定，2.700s/page；0012輸出／mask不變，110012的mask與輸出有變（26,784個輸出像素）；原圖／前後並排` t03-diff-context.png`已目視檢查 | 沒有足夠證據判定整體品質較佳，亦無速度收益；**已撤回試改，不整合**，不能以「有變」當「改善」 |
| T04 | 現有models/ocr僅alphabet＋48px checkpoint，沒有Paddle ONNX主模型；ORT1.20.1、Transformers4.52.3。前次只有preprocess控制證據，沒有實際Paddle辨識結果 | **尚未完成模型實測，不整合**。下一階段需隔離下載Paddle模型，對人工標註長句比較CER／顯存／時間；不得標為已驗證 |
| T05 | `t05_t06_runtime.py`：真實偵測／OCR／refined mask＋最終上游helper＋真實LaMa CUDA；兩張2137×1440圖，先暖機，再baseline→solid→block→block→solid→baseline。純色填色各命中9／11區，但都有剩餘mask仍跑整頁模型；0012平均0.364→0.575s，110012為0.370→0.567s | 修復階段**慢58.0%／53.3%**；含填色成本、不含已存在MangaLens的偵測時間。不是端到端數字。未改production，**不整合**。填色helper遮罩外像素不變，但後續既有整頁resize可改變外部像素 |
| T06 | 與T05同次實測，CUDA自然尺寸、無bucket，每頁11塊。0012平均0.364→1.346s，110012為0.370→1.355s；逐塊只回寫mask，遮罩外像素完全保留 | 修復階段**慢269.9%／266.6%**；既有wholepage更快。未改production，**不整合**；沒有憑ROCm說明推估CUDA收益 |
| T07 | `t07_runtime.py`隔離載入127時點generic配套與mask helper，實際OpenCV核心處理300×5000直圖／5000×300橫圖跨縫點陣。兩方向原mask22,400像素，保留22,200→22,400；約0.065→0.050s及0.063→0.051s | 受控超長圖接縫修復有效；合成bitmap、單次CPU時間，不是漫畫長圖端到端改善。**尚不整合**：需實際長圖及本地bilateral相容移植，普通限高頁不受益 |
| T08 | 查核當前context_size=1，但Sakura._translate的ctx只用於fallback警告；_request_translation只依queries／術語表建立system＋user訊息，未注入prev_context。上游resume相關分支還會停用並行 | 現有Sakura路徑沒有足夠證據受益；**未做支援context之其他LLM實測，不整合**。不能為恢復未使用的context而犧牲書內並行 |
| T09 | 選擇性移植Pillow底圖保存＋helper return＋MangaLens路徑載入。`tests/test_inpainted_sidecar_formats.py`對PNG／JPEG／WebP／AVIF真實保存、重開、RGB色彩檢查，另PNG／AVIF跑實際render管線保存底圖，共6項通過（6.15s） | **底圖資料路徑已實測有效，可納入核心PR**；未移植28623格式查找重構，PSD軟體匯入尚未測。測試使用真實磁碟I/O，沒有OCR／LLM模型 |
| T10 | 本機缺rfdetr、supervision及Koharu權重，現有Transformers4.52.3；新版完整detector還需bubble-context配套 | **尚未完成模型實測，不整合**。需獨立環境及完整12筆後續修正再比較；未升級production依賴 |

實圖命令模板：`rtk proxy C:/Users/faker/miniconda3/envs/manga-env/python.exe -X utf8 scripts/bench_stages.py examples/config.json doc/images/0012.png doc/images/110012.png --repeat 2 --translator original --dump .omx/validation/upstream-20261204/<case>.json --save .omx/validation/upstream-20261204/<case>-images --no-sync`。各helper實測腳本及JSON／圖片在同一validation目錄，未納入PR。

歷史回歸（測試隔離修正前）：完整tests曾為292通過／1失敗＋75 subtests。失敗為`test_api_fallback_is_visible_on_page_without_discarding_source`的caplog空字串；乾淨HEAD隔離worktree亦重現相同失敗，另因未追蹤examples/config.json不存在而多1個配置失敗。Sakura測試檔單獨執行19通過（2.82s），確定有既存測試順序／全域logging隔離問題，當時不能報整套全綠。12-05已修正測試隔離，最終全套結果見續作紀錄。

重跑命令：`rtk proxy C:/Users/faker/miniconda3/envs/manga-env/python.exe -X utf8 -m pytest tests/test_save_outcome.py tests/test_pipeline_filtered_regions.py tests/test_pipeline_backpressure.py -q --disable-warnings`。

> 進度紀錄，每完成一步即更新。量測工具：`scripts/bench_stages.py`（逐 stage 計時，translator=original 隔離 LLM）。

## 環境
- 機器：M5 Pro / 64GB，PyTorch 2.15 MPS
- venv：`.venv`（uv, py3.12, requirements_metal.txt），models：`models/`（自動下載）
- LLM：oMLX `http://127.0.0.1:8000/v1`，model `sakura-14b-qwen2.5-v1.0-q4km`（需 Splash 後端）
- 樣本：`doc/images/0012.png`、`doc/images/110012.png`（1440×2137），repeat 3 → 9 頁計時（第 1 張 warm-up 不計）
- Rollback：`git checkout -- <file>`；刪 `.venv` `models` 即還原環境

## 基準（2026-11-13，未改動）
wall/page = **4.12s**

| stage | s/page | 佔比 |
|---|---|---|
| inpainting | 1.41 | 34.6% |
| ocr | 0.95 | 23.0% |
| detection (DBNet 0.46 / MangaLens 0.05 / YOLO 0.02) | 0.55 | 13.3% |
| mask_refinement | 0.22 | 5.2% |
| textline_merge | 0.22 | 5.2% |
| text_rendering | 0.13 | 3.1% |
| 未歸屬 overhead | ~0.9 | ~22% |

Profile 熱點：gc.collect ×6/page 0.43s；get_image_md5 PNG 編碼 ×3/page 0.26s；OCR xpos `.to()` 0.28s；bilateralFilter d=17 0.34s；panel detection 每頁 IndexError（0.13s，功能 bug）。

## 計畫

### Phase 1 — 輸出不變的 overhead 清除（目標 −21%）
- [x] 0. 擴充 bench：`--dump` 輸出 OCR 文字 + 渲染圖 md5；基準跑兩次 dump 完全一致（MPS 確定性 OK）
- [x] P1. `gc.collect` 降頻：非 CUDA 只在批次邊界（aggressive）回收；CUDA 行為不變（無法在此驗證 CUDA，不動）
  - `manga_translator.py` `_cleanup_gpu_memory` / `_run_inpainting` / `_run_text_rendering`；`inpainting/common.py`
- [x] P2. `get_image_md5` 改 hash `size + tobytes()`；已確認只用於同次執行內的 context key 與 debug 資料夾名（含 timestamp），無跨次依賴
- [x] P3. `ocr/xpos_relative_position.py` XPOS sin/cos 表依 (len, offset, downscale, device, dtype) memoize；CPU/MPS 單元比對 `torch.equal` 一致
- [x] 驗證：dump 與基準 byte-identical；bench 結果見下
- Pass：輸出完全一致 且 wall/page ≤ 3.5s；Fail → 逐項 revert 定位
- **結果：PASS** — wall/page 4.12s → **3.33s（−19%）**，輸出 byte-identical

| stage | 基準 s/page | Phase 1 後 | 差 |
|---|---|---|---|
| inpainting | 1.43 | 1.29 | −0.14（gc 移除） |
| ocr | 0.94 | 0.74 | −0.20（XPOS 快取） |
| detection | 0.56 | 0.54 | −0.02 |
| text_rendering | 0.13 | 0.05 | −0.08（gc 移除） |
| 未歸屬 overhead | ~0.6 | ~0.26 | −0.34（gc + md5） |

註：bench 為 batch_size=1，每頁都是批次邊界；實際 batch_size=3 時 gc 次數更少，效益應 ≥ 此值。

### Phase 3 — LLM 量測（已完成，提前執行）
- [x] oMLX/Splash 不支援 Sakura（Splash 只服務指定 Qwen3.x 模型）→ 改用 llama.cpp
  - `llama-server -m ~/.omlx/models/SakuraLLM/Sakura-14B-Qwen2.5-v1.0-GGUF/sakura-14b-qwen2.5-v1.0-q4km.gguf --port 8080 -ngl 999 -c 8192`（log: /tmp/mtbench/llama.log）
  - 專案預設 `SAKURA_API_BASE=http://127.0.0.1:8080/v1`，免設定
- [x] bench 加 `--translator sakura`；0012.png ×8 頁
- **結果：含 LLM 每頁 7.66s，LLM 佔 4.10s（53.6%）** — 推翻「LLM 佔比不大」的假設
  - 每頁 1 個 request，輸出 ~110 tokens，decode ~27 tok/s（M5 Pro, 14B Q4）；prompt eval 可忽略 → 時間 = 輸出 token 數 / decode 速度
  - 註：batch_size=1；batch_size=3 時總輸出 token 不變，每頁 LLM 時間預期相近（待驗）

| stage | s/page | 佔比 |
|---|---|---|
| LLM（sakura） | 4.10 | 53.6% |
| inpainting | 1.45 | 18.9% |
| ocr | 0.80 | 10.4% |
| detection | 0.54 | 7.0% |
| 其他 | 0.77 | 10.1% |

### 範圍調整（2026-11-13 10:45）
- 使用者指示：LLM 不在範圍（實際生產機為 Windows RTX 5090，LLM 快 10× 以上），只評估 LLM 以外瓶頸
- **生產平台是 CUDA** → 優先處理 CPU-bound 項（5090 上 GPU 階段大幅縮短，CPU 項佔比上升）
- ⚠️ Phase 1 的 P1（gc 降頻）刻意保留 CUDA 行為 → **在 5090 上沒有效果**；P2/P3 跨平台有效

### Phase 1 後非 LLM 熱點（M5 Pro，3.33–3.42s/page，cProfile）
| 項目 | s/page | 類型 | 5090 上預期 |
|---|---|---|---|
| inpainting LaMa 推論 | 1.29 | GPU | 大幅縮短 |
| OCR 48px beam search | 0.74 | 混合：逐 token 迴圈 + `nonzero()` 每步同步 + Python | 縮短有限（launch/sync-bound） |
| CUDA 上每頁 gc.collect ×~6 | (~0.43，MPS 已移除) | CPU | **不變，P1 未套用 CUDA** |
| bilateralFilter d=17（偵測 0.21 + mask 0.10） | 0.31 | CPU (OpenCV) | 不變 |
| sort_regions（panel 偵測 LSD，且每頁 IndexError） | 0.22 | CPU | 不變 |
| mask_refinement 其餘 | ~0.12 | CPU | 不變 |
| DBNet forward | 0.15 | GPU | 縮短 |
| rendering | 0.09 | CPU | 不變 |
| MangaLens / YOLO | 0.07 | GPU | 縮短 |
- 注意：5090 上的實際比例未量測，以上「預期」為依類型推論；需在 Windows 跑 bench 確認

### 目標再調整（2026-11-13 10:50）
- 使用者目前無 Windows 可跑；**在 Mac 上完成 workflow 最佳化與實測**，最後產出交接報告給 Windows agent（CUDA 需驗證項目標註）

### Phase 2 進度
- [x] **T1 P1 統一至 CUDA**：所有裝置 gc.collect 只在批次邊界；CUDA 每頁仍保留 `empty_cache`（`_cleanup_gpu_memory(gc_collect=False)`）
  - ⚠️ Windows agent 需驗證：長批次 VRAM 不持續上升；若上升，`_run_inpainting` 改 `gc_collect=True`
- [x] **T2 panel 偵測 IndexError**：根因 = OpenCV 5.0 的 `LineSegmentDetector.detect` 輸出由 (N,1,4) 改 (N,4)；requirements 只寫 `>=4.10` → Mac 裝到 5.0.0
  - 修正：`utils/panel/lib/page.py` `dlines[0].reshape(-1, 4)`（4.x / 5.x 相容）
  - 修好後 panel 偵測實際成本 0.37s/page（純 CPU）→ Windows 若為 OpenCV 4.x，**目前每頁就在付這個成本**
  - 優化（輸出完全一致）：`segment.py union_all` 的 `used` list→set（同 __eq__ 語意）；`panel/__init__.py` 3 通道 uint8 直接傳 array，免暫存 PNG 往返 → **0.37 → 0.27s**
  - 評估未採用：先縮圖再偵測（1280 邊：0.21s，2 頁結果一致；1024 邊漏 panel）→ 安全邊際不足，列為 Windows agent 可選實驗
  - 新基準 base2：OCR 文字集合相同、輸出圖 byte-identical，僅文字順序改為 panel 排序（預期行為）；wall 3.33s
- [x] **T3 bilateralFilter**
  - mask_refinement：改為逐區塊濾波（區塊 + d//2 邊界），305 個矩形含四邊 **bit-identical**；整體輸出與 base2 一致 → mask_refinement **0.21 → 0.13s**（已採用）
  - 偵測 d=17→9（未改預設，待確認）：detection 0.54→0.34s、wall 3.38→3.06s；OCR 僅少了誤判的 `￡ェ`（擬聲詞「ガチャッ」）
    - 目視對照 `ab_bilateral_d9.jpg`：泡泡內一致；d=17 把擬聲詞誤判為文字並抹除改寫成亂碼，d=9 保留原圖 → d=9 在此樣本較佳
    - 風險：僅 2 頁，可能在其他頁漏掉真文字 → Windows agent 以更多頁驗證
- [x] **T4 inpainting 裁切策略**（新 config `inpainter.inpainting_crop_pad`，預設 0 = 原行為）
  - 實作：`inpainting/__init__.py` `_dispatch_with_crops` + `_mask_crop_boxes`；只寫回 mask 像素
  - 第一版「重疊即合併成外接矩形」產生 1342×824 大框 → pad64 僅 1.26→1.05s、pad128 反而 1.64s
  - 改為「合併後面積 ≤ 兩框面積和才合併」：成本 ≈ 面積線性（單次呼叫 overhead ~0.03s）
  - **結果：pad64 inpainting 1.26→0.73s（−42%，wall 2.79s）；pad32 → 0.52s（−59%，wall 2.51s）**
  - 目視 `ab_inpaint_crop.jpg`（差異最大的 8 區）：pad64 ≈ 整頁；pad32 部分振假名區殘影略多；全頁平均像素差 0.2–0.33/255
  - 建議：pad64 為預設候選；Windows agent 以更多頁目視確認
- [x] **T5 OCR**：`model_48px.py` 逐 i membership 改 set（輸出一致，增益 ~0.01s）；beam 5→3→2：OCR 0.71→0.67→0.64s，文字一致 → 增益小，判定為逐步同步 / launch bound，不改
- [x] **T6 交接報告**：`doc/perf/optimization-report.md`（含 A/B 圖 `doc/perf/*.jpg`）
- **最終**：預設設定 3.24s（−21%）；+ pad64 + d=9 → **2.49s（−40%）**

### Phase 2（修訂）— 依新數據重排
- [ ] ~~P6~~（LLM 相關，暫緩）開 `batch_concurrent`（既有四執行緒流水線）讓 LLM 與影像階段重疊**
  - 理想 wall ≈ max(LLM 4.1, 影像 3.3) ≈ 4.1–4.5s/page（約 −40%）
  - 風險：llama.cpp Metal 與 torch MPS 共用 GPU 互搶；先實測再判斷；輸出應與序列模式一致（需比對）
- [ ] **P4b. inpainting 改裁切策略**：目前整頁縮到 1408×2048 全圖推論再只貼回 mask
  - 實測 mask 只佔頁面 11–13%；連通區塊 +64px 邊界的裁切區佔 37–41%（+32px：25–28%，+128px：57–62%）
  - 預估 inpainting 1.45 → ~0.6–0.9s；且裁切區可用原解析度，不必縮圖
  - 風險：LaMa 依賴全域上下文（FFC），邊界太小可能紋理不連續 → 目視 A/B（pad 64 / 128）
- [ ] P4. inpainting_size 2048 → 1536（若 P4b 效果不足才考慮）
- [ ] P5. bilateralFilter d 17 → 9（−6%，需比對偵測框）
- Pass：使用者目視接受；P6 需輸出一致

### 不做
- LaMa fp16（模型崩壞）/ bf16（MPS 模擬變慢）；YOLO OBB（僅 0.4%）
- panel detection IndexError：屬功能 bug，另案處理（修好不會變快）

## 進度紀錄
- 2026-11-14 Windows 接手盤點完成：目前 `debug/perf-optimization@79aa0cb`；正式環境 Python3.12.13／torch2.8.0+cu128／CUDA12.8 可用／OpenCV4.13.0／threads16。未執行本分支效能測試，未修改production。統整計畫：`.omx/plans/windows-perf-validation-20261114.md`。先驗 panel／ROI／OCR／hash 等價與收益，再單獨加入廣泛GC；6頁預篩通過才擴樣與一次長跑。Windows stash `c71b44ab` 保留；RAM95／CLI overrides／profiling與啟動器需選擇性整合，不能整包套回。Mac21%／40%不是Windows端到端收益。
- 2026-11-13 10:20 建立計畫，開始 Phase 1
- 2026-11-13 10:35 Phase 1 完成並驗證（−19%，輸出一致）；未 commit，`git diff` 4 檔 +26/−18
- 規則：途中遇到需安裝的依賴，先停下回報使用者，不先跑完
- 2026-11-13 11:20 Phase 2 完成，交接報告寫入 doc/perf/
- 2026-11-13 10:55 範圍改為非 LLM；重新 profile，熱點依 GPU/CPU 分類
- 2026-11-13 10:45 Phase 3 完成：LLM 佔 54%；Phase 2 重排（P6 並行、P4b 裁切優先）

### 2026-11-17 最終 commit 收斂
最終採用 Bcpu，C1 已撤回原 GC 策略；12頁非 LLM 配對減時18.5%。含 C1 的30.7%及正式單輪8.8%不作最終收益承諾。commit 前99 tests及62 subtests通過（5.75秒）。crop=0、d=17、測試 FP32維持；不再長跑。分項 commits推送 feat/windows-pipeline-performance 並開至 main 的 PR。本機啟動器、圖片、logs、worktree與.omx資料不納入。

交付紀錄（2026-12-05）：程式與回歸測試commit 7d2a3b2068a9b273eb93fa89771d17c800183a67 已推送 ix/upstream-validated-core，已建立 [PR #5](https://github.com/ch010060/manga-translator-ui/pull/5)。僅含P01／P02／P03／T09及其驗證；未merge。Koharu、Paddle等隔離權重／新依賴／.omx原始實驗資料及使用者工具設定均未提交。Koharu完整報告為 .omx/validation/upstream-20261205/koharu/findings.md，受控loopback不代表真實LLM品質，兩語版本不代表兩個獨立漫畫畫面。
