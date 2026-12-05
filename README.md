# 文件智慧問答 AI Agent（HW3）

本專案以國立臺北大學校園規章為知識庫，使用 Python、Document Search Tool、State-based Decision 與本地 Ollama / Qwen3-4B 建立文件問答 Agent。HW3 延續 HW2，加入查詢理解、結構化輸出、模糊語意澄清與證據充分性分類，並保留 Baseline 模式進行比較。

本系統為課堂作業，收錄文件不保證為現行最新版；回答不取代校方正式公告或行政單位解釋。

## 1. 系統需求及模型

- Podman（Windows 需可運行的 Podman Machine；實測 Podman 6.1.4 / WSL2）。
- Ollama 本地模型伺服器（位於容器外，須支援 JSON Schema structured outputs）。
- `qwen3:4b`：4B 參數、GGUF、Q4_K_M，實測模型大小約 2.50 GB。
- Python 3.11：容器已包含；本機開發時才需另外安裝。程式只使用 Python 標準函式庫，不需額外 pip 套件。
- 模型來源：[Qwen3-4B 模型卡](https://huggingface.co/Qwen/Qwen3-4B)（Apache-2.0）；[Ollama 模型庫](https://ollama.com/library/qwen3)。模型權重需自行下載，不包含於 Git Repository 或 Agent Image。系統不使用商業雲端 LLM API。

## 2. 專案結構及資料來源

```text
.
├── README.md
├── Containerfile
├── requirements.txt
├── documents/
│   ├── index.json
│   └── source_pdfs/
├── src/
│   ├── main.py
│   ├── agent.py
│   ├── search_tool.py
│   ├── llm_client.py
│   └── query_understanding.py
├── tests/
│   ├── test_agent.py
│   ├── test_search.py
│   └── test_query_understanding.py
└── evaluation/
    ├── test_dataset.json
    ├── run_evaluation.py
    └── results/
```

| 收錄文件 | PDF 記載版本 | 索引區塊數 |
|---|---|---:|
| 國立臺北大學學生請假規定 | 113/04/16 校長核定 | 13 |
| 國立臺北大學學生獎懲辦法 | 111/11/16 修正通過 | 22 |
| 國立臺北大學學生銷過實施要點 | 101/04/12 發布 | 5 |

共 40 個條文區塊，執行時直接讀取 `documents/index.json`，不需重新解析 PDF。101 年版銷過要點第一條所引用的獎懲辦法條號與收錄的 111 年版不同，保留原文而不推定最新有效條文。

## 3. Agent 架構

```mermaid
flowchart TD
    A[使用者問題] --> B[LLM 查詢理解]
    B -->|clarify| C[提出澄清問題]
    B -->|refuse| D[拒答]
    B -->|search| E[文件檢索工具]
    E -->|無候選條文| D
    E -->|有候選條文| F[LLM 證據充分性判定及回答]
    F -->|partial 或 none| D
    F -->|complete| G[驗證證據編號]
    G -->|有效| H[回答與來源引用]
    G -->|無效| D
```

Baseline：原始規則式關鍵字抽取 → 檢索 → LLM 判定證據並回答。Enhanced：LLM 分析意圖、改寫查詢、選擇受限詞彙，再依 `search` / `clarify` / `refuse` 分支執行；回答階段使用原始問題及候選條文。JSON Schema 限制輸出結構，Python 再驗證欄位及來源。查詢理解與回答均使用同一個本地模型。

檢索使用關鍵字覆蓋率（命中詞數 / 查詢詞總數），門檻 0.5，Top-3；不是 Embedding 或向量語意檢索。Enhanced 額外分類 `complete`、`partial`、`none`，後兩者拒答。有效的來源編號及模型自評 `complete` 不代表答案已經通過語意驗證。

## 4. 準備 Ollama

安裝 [Ollama](https://ollama.com/download)，在 Windows PowerShell 執行：

```powershell
ollama pull qwen3:4b
ollama list
curl.exe http://127.0.0.1:11434/api/tags
```

若回傳含 `qwen3:4b` 的 JSON，代表本機 API 正常。容器連線需另外驗證。

## 5. 使用 Podman 建置及執行

以下為 Windows PowerShell 實測環境的操作方式。在專案根目錄執行：

```powershell
podman machine list
podman info
podman build -t campus-agent-hw3 -f Containerfile .
podman run --rm campus-agent-hw3 python -m unittest discover -s tests -v
```

若 Machine 未建立，先 `podman machine init`；若已建立但停止，執行 `podman machine start`。Linux 原生 Podman 一般不需 Machine。單元測試不需 Ollama，預期 `Ran 35 tests ... OK`，其中 HW2 原有 14 項、HW3 新增 21 項；使用模擬模型的測試不代表真實問答準確率。

### 5.1 驗證容器連線

```powershell
podman run --rm campus-agent-hw3 python -c "import urllib.request; print(urllib.request.urlopen('http://host.containers.internal:11434/api/tags', timeout=10).read().decode())"
```

若回傳模型清單，即可執行問答。若此主機名稱不可用，需依平台的網路設定指定容器可存取的 Ollama 位址。

### 5.2 真實問答

```powershell
podman run --rm campus-agent-hw3 python src/main.py "銷過後操行分數會恢復嗎？" --mode enhanced --trace
podman run --rm -it campus-agent-hw3 python src/main.py --mode enhanced --trace
podman run --rm campus-agent-hw3 python src/main.py "被記過後可以消除紀錄嗎？" --mode baseline --trace
```

互動模式輸入 `exit` 或 `quit` 結束；`--json` 可輸出完整 JSON。CLI 預設為 enhanced，批次評估預設為 baseline。若 Ollama 位址不同，可使用 `podman run --rm -e OLLAMA_URL=http://可達主機位址:11434 -e OLLAMA_MODEL=qwen3:4b ...`（請替換位址及補齊 Image 和命令）。

| 測試問題 | 預期狀態（Enhanced） |
|---|---|
| 銷過後操行分數會恢復嗎？ | answered |
| 被記過後可以消除紀錄嗎？ | answered |
| 這樣可以請幾天？ | clarification_needed |
| 學校咖啡廳珍珠奶茶多少錢？ | no_result |

上述四題在 Windows / WSL2 Podman 實測均符合預期狀態，但回答可能缺少條件，模型輸出也可能隨執行而變動。

## 6. 本機開發與實驗重現

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m unittest discover -s tests -v
python src/main.py --mode enhanced --trace
```

本機預設 Ollama 位址 `http://localhost:11434`；如環境變數另有設定，需確認指向正確服務。

30 題測試集包含標準用語 6 題、同義／口語 8 題、模糊語意 6 題、條件及多條文 6 題、知識庫外 4 題。固定收錄文件、模型、Top-3 及 0.5 門檻，比較原始與強化流程。強化流程同時新增 LLM 查詢理解、領域詞彙與證據分類，結果反映整合效果，不是單一元件的消融實驗。

```powershell
python evaluation/run_evaluation.py --label reproduce_before --mode baseline
python evaluation/run_evaluation.py --label reproduce_after --mode enhanced
python evaluation/run_evaluation.py --label reproduce_retrieval --mode baseline --retrieval-only
```

使用新 label 可避免覆蓋原始 `before.json`、`after_v3.json` 及對應 review CSV。純檢索模式僅用於 Baseline 檢索分析。若要在容器快速驗證評估工具：

```powershell
podman run --rm campus-agent-hw3 python evaluation/run_evaluation.py --label container_smoke --mode enhanced --limit 2
```

容器內輸出位於 `/app/evaluation/results/`，使用 `--rm` 且未掛載目錄時，結果會隨容器刪除。若需保留，可在 PowerShell 使用以下命令將結果寫回本機（先建立資料夾）：

```powershell
New-Item -ItemType Directory -Force evaluation/results | Out-Null
podman run --rm -v "${PWD}/evaluation/results:/app/evaluation/results" campus-agent-hw3 python evaluation/run_evaluation.py --label container_reproduce --mode enhanced --limit 2
```

掛載指令為保存結果的選用方式，未在本次 Windows 實驗中實測；若平台掛載不相容，可保留容器後用 `podman cp` 匯出。

## 7. 實驗結果（2026/12/05）

| 指標 | HW2 Before | HW3 After V3 |
|---|---:|---:|
| 檢索命中率 | 12/20 (60%) | 15/20 (75%) |
| 處理行為正確率 | 16/30 (53.33%) | 22/30 (73.33%) |
| 來源引用命中率 | 12/20 (60%) | 15/20 (75%) |
| 同義問法檢索命中率 | 1/8 (12.5%) | 5/8 (62.5%) |
| 模糊問題澄清率 | 0/6 | 2/6 (33.33%) |
| 平均延遲（秒） | 7.6351 | 22.6697 |
| 平均 LLM 呼叫次數 | 0.6 | 1.8 |

檢索／引用命中率僅統計具有預期來源的 20 題，依測試集的來源匹配規則計算；處理行為正確率僅檢查回傳狀態，並非答案語意準確率。部分題目用於開發除錯，不能視為完全獨立的測試集。

容器驗證：35 項單元測試通過、四題互動測試符合預期狀態、兩題批次評估正常完成（檢索／引用 1/2、行為 2/2、平均延遲 21.8647 秒）。此為部署驗證，不與完整 30 題作準確率比較。尚未在其他實體平台驗證。

## 8. 常見問題與限制

| 狀態 | 說明 |
|---|---|
| `clarification_needed` | 意圖不明確，提出澄清問題；本版不保存多輪對話，請重新輸入完整問題。 |
| `no_result` | 問題超出範圍或沒有符合門檻的條文。 |
| `insufficient_evidence` | 候選文件不足以確認答案。 |
| `llm_connection_error` | 確認 Ollama 服務、模型、端點及容器網路。 |
| `llm_response_error` | 模型輸出格式不符合預期或解析失敗。 |
| `invalid_evidence_ids` | 引用未對應本次候選來源。 |
| `invalid_input` / `tool_error` | 輸入無效或搜尋工具錯誤。 |

### Windows 容器連線逾時

先檢查 Ollama 監聽位址：

```powershell
Get-NetTCPConnection -LocalPort 11434 -State Listen
```

若僅監聽 `127.0.0.1`，容器可能無法連線。本次實測透過停止舊 Ollama 服務，在 PowerShell 設定以下變數後重新啟動，成功恢復連線：

```powershell
$env:OLLAMA_HOST = "0.0.0.0:11434"
ollama serve
```

也可於 Windows 使用者環境變數設定 `OLLAMA_HOST`，重新啟動 Ollama 後生效。保留服務終端機，另外開一個終端機執行容器測試。此設定會監聽所有 IPv4 介面，應維持防火牆啟用並限制存取至可信介面，不應公開至公用網路或網際網路。測試完成後可停止服務，或恢復僅本機監聽。若仍逾時，檢查主機名稱解析、WSL2 網路及防火牆，不應直接停用防火牆。

### 已知限制及 HW4 方向

- LLM 可能加入不相關關鍵字，造成原本可命中的條文排名降低。
- 模糊性判定及證據分類仍可能誤判；JSON Schema 只能限制格式，不能保證語意正確。
- 正確引用不代表回答忠於原文，仍可能漏掉必要條件或錯解條文。
- 兩階段模型呼叫增加推理成本；HW4 可評估條件式呼叫、結合原始及改寫查詢、證據一致性驗證及語意檢索。
- 知識庫範圍及文件版本固定，需另行維護。
