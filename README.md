# 文件智慧問答 Agent — HW4

國立臺北大學校園規章問答；以本地 Ollama / Qwen3-4B、Python 文件搜尋工具、狀態式決策及來源檢查完成單輪查詢。HW4 新增原始與改寫檢索融合、Fast Path 條件式路由、引用原文片段檢查與明確平台操作範圍護欄。既有 `baseline`（HW2）、`enhanced`（HW3 V3）保留，預設 `final`（HW4）。

**適用範圍：** 3 份公開校規（40 個條文區塊）；僅供文件查詢參考，不代表最新法規或校方正式解釋。無網路爬蟲、長期 Memory、Embedding、向量資料庫或雲端 LLM。

## 1. 系統需求

- Podman Engine（Windows 需 Podman Machine，例如 WSL2）；建置 Python 3.11-slim 映像。Python 執行只用標準函式庫，無額外 pip 依賴。
- 容器外的 Ollama，模型 `qwen3:4b`。首次拉取模型約 2.5 GB（HW3 使用 Q4_K_M）；實際 RAM/VRAM 與模型版本依主機而異。
- 可讀取專案目錄；首次拉取映像及模型需網路。離線問答本身不需要外部 API。

`documents/index.json` 已建立索引，無須重跑 PDF 解析。原始 PDF 放在 `documents/source_pdfs/`。

| 文件 | PDF 記載版本 | 條文區塊 |
|---|---|---:|
| 學生請假規定 | 113/04/16 校長核定 | 13 |
| 學生獎懲辦法 | 111/11/16 修正通過 | 22 |
| 學生銷過實施要點 | 101/04/12 發布 | 5 |

101 年版銷過要點第一條引用獎懲辦法第十四條，111 年版則於第十七條規範銷過。保留來源版本，不自行改寫交叉引用。

## 2. 安裝與建置（Windows PowerShell）

在專案根目錄執行：

```powershell
ollama pull qwen3:4b
ollama list
curl.exe http://127.0.0.1:11434/api/tags
podman --version
podman machine list
podman info
```

若 Podman Machine 尚未建立，先 `podman machine init`；若停止，執行 `podman machine start`。Ollama 未服務時開啟 Ollama 或依安裝方式啟動 `ollama serve`。

```powershell
podman build -t campus-agent-hw4 -f Containerfile .
podman run --rm campus-agent-hw4 python -m unittest discover -s tests -v
podman run --rm campus-agent-hw4 python -c "import urllib.request; print(urllib.request.urlopen('http://host.containers.internal:11434/api/tags', timeout=8).status)"
```

預期單元測試顯示 50 項 OK；連線檢查 200 才表示容器能存取 Ollama。HW4 於 Windows 本機完成 50 項測試（0.033 秒）、容器內完成 50 項測試（0.013 秒），容器實際病假問答成功，回傳第四條、頁碼、版本與 direct Trace。

## 3. 執行

```powershell
podman run --rm -e OLLAMA_URL=http://host.containers.internal:11434 -e OLLAMA_MODEL=qwen3:4b campus-agent-hw4 python src/main.py "病假應於何時提出申請？" --trace
podman run --rm -it -e OLLAMA_URL=http://host.containers.internal:11434 campus-agent-hw4 python src/main.py --mode final --trace
```

互動模式輸入 exit 或 quit 離開。可加 `--json` 查看完整機器可讀輸出（含引用摘錄與 Trace）。每輪獨立，澄清後請重新輸入完整問題。使用 `--mode enhanced` 切回 HW3。

成功預期為 `answered` 並附文件、條號、頁碼、版本；證據不足或不在範圍則拒答；問題模糊則提出澄清問題。實際文字依模型回應。

環境變數：

| 變數 | 本機預設 / 容器預設 |
|---|---|
| OLLAMA_URL | http://localhost:11434 / http://host.containers.internal:11434 |
| OLLAMA_MODEL | qwen3:4b |
| API timeout | 程式預設 90 秒／每次呼叫 |

部署前須確認容器可存取主機 Ollama API；Windows 可按網路環境設定 OLLAMA_HOST，限制於可信任的網路介面，勿將服務暴露於公網。

## 4. 評估

2026-12-26 本機三組模型實測全部完成：

| 資料集／模式 | 檢索 | 行為 | 引用 | 平均秒數 |
|---|---:|---:|---:|---:|
| 新增集 enhanced | 7/12 | 10/16 | 7/12 | 22.9740 |
| 新增集 final | 11/12 | 14/16 | 11/12 | 37.5556 |
| 回歸集 final | 19/20 | 23/30 | 16/20 | 28.9533 |

原始結果、語意初步複核及 Podman 驗收摘要保存於 evaluation/results。引用命中不等於語意正確；新增集嚴格語意複核 4/16 → 10/16（AI 輔助，未經獨立人工評審）。平均 LLM 呼叫數由 1.875 降至 1.6875（新增集），但平均延遲上升。回歸集 direct 6 題平均 25.24 秒、query_understanding 23 題平均 31.18 秒、scope guard 1 題約 0 秒；題目不同，不能單憑平均數證明路徑的因果效能。仍有過度拒答、錯答與未澄清案例。容器已通過單元測試及一題端到端問答，完整批次實驗為本機執行，未於第二台獨立機器驗證。

### 4.1 本機 Python 開發

```powershell
python -m unittest discover -s tests -v
python evaluation/run_evaluation.py --mode enhanced --dataset holdout_dataset.json --label hw4_holdout_hw3
python evaluation/run_evaluation.py --mode final --dataset holdout_dataset.json --label hw4_holdout_final
python evaluation/run_evaluation.py --mode final --dataset test_dataset.json --label hw4_regression_final
```

### 4.2 Podman（選用：批次重現）

在 PowerShell 專案根目錄建立結果資料夾，掛載到容器中（若主機的 Podman 不支援該路徑，改用能被 Machine 存取的絕對路徑）。

```powershell
New-Item -ItemType Directory -Force evaluation/results | Out-Null
podman run --rm -v "${PWD}/evaluation/results:/app/evaluation/results" -e OLLAMA_URL=http://host.containers.internal:11434 campus-agent-hw4 python evaluation/run_evaluation.py --mode enhanced --dataset holdout_dataset.json --label podman_hw3_holdout
podman run --rm -v "${PWD}/evaluation/results:/app/evaluation/results" -e OLLAMA_URL=http://host.containers.internal:11434 campus-agent-hw4 python evaluation/run_evaluation.py --mode final --dataset holdout_dataset.json --label podman_hw4_holdout
podman run --rm -v "${PWD}/evaluation/results:/app/evaluation/results" -e OLLAMA_URL=http://host.containers.internal:11434 campus-agent-hw4 python evaluation/run_evaluation.py --mode final --dataset test_dataset.json --label podman_hw4_regression
```

每題完成寫入 JSON；結束輸出 CSV。label 不可重覆，避免覆蓋原始證據。每題查詢只送 question；標註來源和答案不送模型。人工填寫 CSV 的 manual_pass、review_note，確認期限、條件、例外、來源及澄清品質。

若模型無法使用，可執行檢索元件比較：

```powershell
python evaluation/run_evaluation.py --mode baseline --retrieval-only --dataset holdout_dataset.json --label local_baseline
python evaluation/run_evaluation.py --mode final --retrieval-only --dataset holdout_dataset.json --label local_raw
```

此模式只比較原始關鍵字檢索，不呼叫模型、不執行完整融合、行為及引用皆 N/A，不可當作回答準確率。已附 30 題開發回歸集與新增 16 題測試集的離線結果。

## 5. 目錄與異常處理（Error Handling & Guardrails）

```text
src/                 CLI、Agent、檢索、查詢理解、Ollama API
documents/           原始 PDF 與條文 JSON
evaluation/          30 題回歸集、16 題新增集、runner、結果
tests/               原 35 項 + 新 15 項單元測試
Containerfile        Podman 建置設定
requirements.txt    Python 標準庫，無第三方依賴
```

| 狀態 | 意義 / 處理 |
|---|---|
| invalid_input | 空白輸入，重問 |
| no_result | 範圍外或候選不足；補充條件或找校方文件 |
| clarification_needed | 資訊不完整；重送完整問題 |
| insufficient_evidence | 證據不足，或 HW4 原文摘錄檢查不通過 |
| invalid_evidence_ids | 來源 ID 不存在或缺少引用 |
| tool_error | 確認 index.json 存在且可讀 |
| llm_connection_error | 模型 API 連線失敗或逾時，終止本輪，不生成替代答案 |
| llm_response_error | 模型回傳格式異常；確認 Ollama 支援 Schema |
| answered | 有有效引用；仍須核對原文語意，不是校方正式答案 |

### 防護機制與限制

- 明確平台操作問題使用範圍護欄，可直接拒答而不呼叫 LLM（Q30）。
- 原問題包含明確假別時，限制不同假別的擴展詞。
- complete 回答須具有效引用 ID 及連續原文摘錄；不合規時回傳 insufficient_evidence。Q02、Q06、Q23 原文摘錄驗證未通過，說明保守驗證可能降低可回答題的成功率。
- 字串及來源驗證不等於語意蘊涵。H01、Q24 引用命中仍存在錯誤或矛盾；應核對原文及必要條件。

HW4 在歷史 HW3 V3（tag: hw3-v3，commit b6ab4f8）上延伸，已於 Windows hw4 分支完成本機模型與 Podman 整合驗收。最終 commit/tag 與遠端發布由專案維護者確認。
