# Technical Requirements Document (TRD): SitePulse AI

## 1. System Architecture Overview
SitePulse AI implements a low-latency, full-duplex WebSocket architecture on **Google Cloud Platform (GCP)** bridging a browser-based WebAudio client with **Vertex AI Gemini Live API (`gemini-2.5-flash`)** via a **Python FastAPI** orchestrator.

```
+-------------------------------------------------------------------+
|                   Browser Client (Antigravity / Web)              |
|  - Mic Capture (16kHz, 16-bit Mono PCM)                           |
|  - AudioWorklet / ScriptProcessor Playback (24kHz PCM + Flush)    |
|  - Live TTFA Latency Gauge + Agent Execution Trace + Action Log   |
+---------------------------------+---------------------------------+
                                  | Bidirectional WebSocket (WSS)
                                  | Binary Audio Frames + JSON Events
+---------------------------------v---------------------------------+
|                Cloud Run: Python FastAPI Orchestrator             |
|  - Google GenAI SDK (`client.aio.live.connect`)                   |
|  - Barge-in / Interruption State Machine                          |
|  - Tool Router -> 6 Mock Enterprise Engineering Sub-Agents        |
+--------+------------------------+------------------------+--------+
         |                        |                        |
         v                        v                        v
+-----------------+    +--------------------+    +------------------+
| Vertex AI       |    | Cloud SQL          |    | Firestore        |
| Gemini Live API |    | (PostgreSQL)       |    | (Real-time DB)   |
| (gemini-2.5-    |    | - Teamcenter PLM   |    | - Aconex TQs     |
|  flash)         |    | - SAP MM Inventory |    | - Punch-Lists    |
|                 |    | - RuleStream C&E   |    | - Handover Wiki  |
+-----------------+    +--------------------+    +------------------+
```

---

## 2. GCP Service Stack & Infrastructure Requirements

| Component | GCP Service | Configuration / Specifications |
| :--- | :--- | :--- |
| **AI Model Runtime** | **Vertex AI (Gemini Live API)** | Model: `gemini-2.5-flash` in `us-central1` (or `asia-south1` where supported). Response modality: `AUDIO` (`Fenrir` voice). |
| **Backend & Frontend Host** | **Google Cloud Run** | Containerized FastAPI + static frontend (`--session-affinity`, `--timeout=3600`, min-instances=1 to eliminate cold starts). |
| **Unstructured RAG** | **Vertex AI Search + GCS** | *Production upgrade path:* Bucket storing IFC P&IDs, Loop Diagrams, and vendor manuals indexed via Discovery Engine. |
| **Structured Enterprise Data** | **Cloud SQL (PostgreSQL 15)** | *Production upgrade path:* Relational tables for `instrument_index`, `teamcenter_bom`, `rulestream_interlocks`, and `sap_mm_stock`. |
| **Live Action Store** | **Cloud Firestore (Native)** | Real-time document collections (`aconex_tqs`, `sap_reservations`, `shift_handover_notes`) with snapshot listeners. |
| **IAM & Security** | **Service Account + Secret Manager** | Cloud Run SA granted `roles/aiplatform.user`, `roles/datastore.user`, and `roles/cloudsql.client`. |

---

## 3. Audio Pipeline & Interruption Handling Specification

### 3.1 Upstream Audio (Client -> FastAPI -> Gemini Live)
* **Format:** Raw Linear PCM (`audio/pcm;rate=16000`), 16-bit signed integer, little-endian, mono channel.
* **Chunk Size:** 2048 or 4096 samples (~128ms–256ms frames) streamed continuously over binary WebSocket frames.
* **Acoustic Resilience:** Browser `getUserMedia` configured with `echoCancellation: true`, `noiseSuppression: true`, and `autoGainControl: true` to isolate speech over plant background audio.

### 3.2 Downstream Audio (Gemini Live -> FastAPI -> Client)
* **Format:** Raw Linear PCM (`24000 Hz`, 16-bit signed integer, little-endian, mono).
* **Jitter-Free Playback:** Frontend schedules incoming `AudioBuffer` chunks sequentially using `AudioContext.currentTime` (`nextPlayTime`).

### 3.3 Mid-Sentence Interruption (Barge-In) Protocol
1. Gemini Live server-side Voice Activity Detection (VAD) detects user speech while model audio is streaming.
2. Gemini emits `server_content.interrupted = True`.
3. FastAPI immediately sends JSON control frame `{"type": "interrupted"}` over WebSocket.
4. Frontend immediately stops all active `AudioBufferSourceNode` instances and resets `nextPlayTime = audioContext.currentTime`, achieving `< 100ms` perceived audio cutoff.

---

## 4. Engineering Sub-Agent Tool Schemas (Function Calling)

All 6 tools are registered in `types.LiveConnectConfig(tools=ENGINEERING_TOOLS)`:

1. `search_digitized_pid_and_index(tag_id: str) -> dict`
   * Queries digitized SmartPlant/AVEVA P&ID index for service description, IFC drawing rev, loop diagram, marshalling cabinet terminal block, calibrated range, and SIL rating.
2. `query_teamcenter_plm(material_code: str) -> dict`
   * Queries Siemens Teamcenter PLM for OEM model, latest datasheet revision, ECN field redline alerts, approved substitute material codes, and FAT certificate numbers.
3. `validate_rulestream_interlock(tag_id: str) -> dict`
   * Queries RuleStream C&E matrix for interlock ID, voting logic (`2oo3`), trip setpoint, final control element actions, and commissioning bypass rules.
4. `check_sap_site_materials(material_code: str) -> dict`
   * Queries SAP MM for site warehouse quantity, laydown yard bin location, incoming GRN shipments, and approved substitute stock levels.
5. `execute_aconex_field_action(action_type: str, tag_id: str, priority: str, summary_english: str) -> dict`
   * **Guarded Write Tool:** System prompt enforces mandatory verbal read-back confirmation before invocation. Supports `RAISE_TQ`, `LOG_PUNCH_ITEM`, and `RESERVE_MATERIAL`.
6. `log_shift_handover_knowledge(equipment_area: str, observation_english: str) -> dict`
   * Translates and structures spoken Hinglish/regional field notes into standardized English shift handover wiki entries.

---

## 5. Latency Telemetry & Observability Specification
* **TTFA Measurement:** FastAPI records `last_user_audio_ts = time.perf_counter()` upon receiving upstream audio frames and computes `ttfa_ms = (first_output_audio_ts - last_user_audio_ts) * 1000` when the first audio part arrives from Gemini.
* **UI Visualization:** JSON event `{"type": "latency", "ttfa_ms": <int>}` updates the live HUD badge in real time so judges can verify sub-second performance during the demo.

---

## 6. Local & Cloud Run Deployment Steps (Antigravity Setup)

### Local Execution
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export GOOGLE_CLOUD_PROJECT="your-gcp-project-id"
export GOOGLE_CLOUD_LOCATION="us-central1"
gcloud auth application-default login
uvicorn main:app --host 0.0.0.0 --port 8080 --reload
```

### Google Cloud Run Deployment
```bash
gcloud run deploy sitepulse-copilot \
  --source . \
  --region us-central1 \
  --platform managed \
  --allow-unauthenticated \
  --session-affinity \
  --timeout 3600 \
  --min-instances 1 \
  --set-env-vars GOOGLE_CLOUD_PROJECT="your-gcp-project-id",GOOGLE_CLOUD_LOCATION="us-central1"
```
