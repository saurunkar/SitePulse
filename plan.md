# SitePulse Voice Copilot — `v2.0` Production Hardening & Next-Version Plan

> [!IMPORTANT]
> **Baseline Audited:** Repository `https://github.com/saurunkar/SitePulse` (`main` @ `98b85d3`). This plan documents the verified `v1.1` baseline alongside the concrete engineering roadmap for **`SitePulse v2.0`**.

---

## 1. Current Baseline Audit (`v1.1`)

### 1.1 Verified Capabilities Working Today
- **Persistent Multi-Turn Full-Duplex Voice Bridge (`backend/main.py` + `frontend/`):**
  - Bidirectional `16 kHz` PCM mic capture (`frontend/audio-processor.js`) and `24 kHz` jitter-buffered playback over `/ws/live` backed by Vertex AI **`gemini-live-2.5-flash-native-audio`**, with `< 100 ms` VAD barge-in audio flush, phone-call silence check-ins, and simulated `85 dB` plant-floor noise testing.
- **Multilingual Enterprise Tool Router & Write-Back Guardrail (`backend/tools.py`):**
  - Parallel tool execution across Digitized P&ID + Siemens Teamcenter PLM (`query_pid_and_plm`), RuleStream C&E (`check_rule_stream_ce`), SAP MM (`check_sap_inventory`), and unstructured SOP/chat/TQ search (`search_field_knowledge`).
  - Deterministic `ConfirmationGate` requiring mandatory spoken read-back + explicit engineer confirmation (*"Haan, kar do"*, *"Aama, pannunga"*, *"Yes, confirm"*) before committing `execute_aconex_field_action`.
- **Dual Cloud + Offline Storage (`backend/db.py`):**
  - Async Cloud SQL PostgreSQL (`asyncpg`) + Cloud Firestore (`AsyncClient`) in production, seamlessly falling back to seeded in-memory SQLite + JSON (`ALLOW_LOCAL_FALLBACK=true`) for zero-dependency local dev and CI (`9/9` `pytest` tests green).

### 1.2 Gaps Targeted for `v2.0`

| # | Domain | Gap Identified in `v1.1` Audit | `v2.0` Resolution |
| :- | :--- | :--- | :--- |
| **1** | **WebSocket Auth, CORS & Quota Protection** | `backend/main.py` sets `allow_origins=["*"]` and deploys `--allow-unauthenticated` with no authentication, session cap, or per-user audio minute quota on `/ws/live`. | Enforce Google Workspace / Field Badge PIN auth (`HttpOnly; SameSite=Strict` session), restricted CORS allowlist, `1` active stream/user, and daily Live API quota + per-IP rate limiting. |
| **2** | **Cloud Run Container & Logging Standards (`AGENTS.md`)** | Single-stage `Dockerfile` runs as `root`, exposes `/health` without `/healthz` `HEALTHCHECK`, and emits plain-text logs without W3C OpenTelemetry `traceparent`. | Multi-stage non-root `Dockerfile` (`UID 10001`), `/healthz` readiness probe, secret-redacting structured JSON stdout logs, and OTel `traceparent` propagation across HTTP, WebSocket, and tool spans. |
| **3** | **Keyless CI/CD & Immutable Image Digests** | `deploy/deploy_antig.ps1` and `cloudbuild.yaml` deploy mutable `:latest` tags rather than immutable `@sha256:...` digests via Workload Identity Federation (WIF). | Add GitHub Actions WIF workflow (zero JSON SA keys) resolving immutable Artifact Registry `@sha256:...` digests before `gcloud run deploy --image`. |
| **4** | **Multimodal Field Vision & PDF RAG** | Current session is audio/text-only and searches small CSV/JSON SOP snippets rather than full engineering PDFs and live camera frames. | Stream `1 FPS` JPEG camera frames into Gemini Live for hands-free nameplate/terminal-block inspection + index IFC P&ID PDFs & vendor IOM manuals in Cloud SQL `pgvector` / Vertex AI Search. |
| **5** | **Noisy-Plant Phonetic Tag Normalization & Dead-Zone Sync** | Heavy `85–95 dB` turbine noise can cause ASR homophones (e.g., *"Inter log"* for *"Interlock"* or split digits in ISA tags), and offline dead zones drop unsent notes. | Add a deterministic **ISA-5.1 Tag & Engineering Homophone Normalizer** before tool lookup + IndexedDB offline store-and-forward sync in `frontend/sw.js`. |

---

## 2. `SitePulse v2.0` Target Architecture

```mermaid
flowchart TD
    PWA["Field Engineer PWA (16kHz Mic + 1 FPS Camera + IndexedDB Offline Queue)"] -->|"Authenticated WSS + OTel traceparent"| Gate["FastAPI Edge Gate (Auth + CORS + Per-User Quota + Rate Limiter)"]
    Gate --> Live["Vertex AI Gemini Live (gemini-live-2.5-flash-native-audio + Vision)"]
    Live --> Norm["ISA-5.1 Tag & Phonetic Homophone Normalizer"]
    Norm --> Router["Parallel ToolRouter + Deterministic ConfirmationGate"]
    Router --> PG["Cloud SQL PostgreSQL 15 + pgvector (P&IDs, PLM ECNs, C&E, SAP, PDF Chunks)"]
    Router --> FS["Cloud Firestore Native (Aconex TQs, SAP Reservations, Shift Handover Wiki)"]
    Router --> Audit["Structured JSON Audit & Cost Telemetry (W3C OpenTelemetry)"]
```

---

## 3. Phased Execution Plan

### Phase 1 — Security, Quota Governance & `AGENTS.md` Compliance
1. **Authentication, Quota & Rate Limiting (`backend/auth.py` + `backend/main.py`):**
   - Add Google Identity OAuth / Field Operator PIN sign-in issuing signed `HttpOnly; SameSite=Strict` session cookies + `X-CSRF-Token` on REST writes, and verify session tokens during `/ws/live` WebSocket handshake.
   - Replace wildcard CORS (`*`) with `ALLOWED_ORIGINS` config validation (`Pydantic v2` `BaseSettings` replacing raw `os.getenv` dataclass in `backend/config.py`).
   - Enforce per-user daily Live audio minute budget (`MAX_DAILY_CALL_MINUTES_PER_USER`), max session duration (`15 min` default), and sliding-window per-IP connection rate limits.
2. **Container, Observability & Keyless WIF Deployment:**
   - Convert `Dockerfile` to a 2-stage `python:3.12-slim` build running as non-root `sitepulse` (`UID 10001`) with `GET /healthz` (`HEALTHCHECK`) alongside `/health` backwards compatibility.
   - Replace `logging.basicConfig` with a secret-scrubbing structured JSON stdout formatter propagating W3C `traceparent` / `logging.googleapis.com/trace` into tool execution traces.
   - Add `.github/workflows/deploy-sitepulse-wif.yml` + upgrade `deploy/deploy_antig.ps1` to resolve immutable `sha256:...` digests and enforce Workload Identity Federation (zero service-account JSON keys).
   - Add `scripts/check_secrets.py` pre-commit and CI secret gate.

### Phase 2 — Multimodal Helmet/Phone Vision & Engineering PDF RAG
1. **Live Camera Frame Inspection (`frontend/` + `backend/main.py`):**
   - Add a PPE-friendly `[Point Camera at Tag / Panel]` toggle in `frontend/index.html` streaming `1 FPS` compressed JPEG frames (`image/jpeg`) into the active `session.send_realtime_input` Live stream so engineers can ask *"Is marshalling TB-14 pe red wire sahi laga hai kya?"* while pointing their phone at the cabinet.
2. **Full-Document P&ID & Vendor Manual RAG (`database/` + `backend/db.py`):**
   - Add `pgvector` embeddings (`text-embedding-004`, `768-D`) over chunked commissioning SOP PDFs, Siemens/Yokogawa/Rosemount IOM manuals, and FAT/SIL certificates stored in GCS with exact page & drawing revision citations.

### Phase 3 — Acoustic ISA Tag Normalizer & Dead-Zone Resilience
1. **ISA-5.1 Phonetic & Fuzzy Tag Resolver (`backend/tag_normalizer.py`):**
   - Normalize spoken/transcribed variants (*"one oh four PT four oh two B"* -> `104-PT-402B`, *"inter log"* -> `interlock`, *"two out of three"* / *"two zero zero three"* -> `2oo3`) using regex + trigram similarity against the active plant's `instruments` index before hitting SQL.
2. **Dead-Zone Store-and-Forward & Enterprise Webhooks (`frontend/sw.js` + `backend/connectors/`):**
   - Queue voice-dictated shift notes and read-back-confirmed TQs in browser IndexedDB when underground/turbine-hall connectivity drops, auto-replaying with idempotency keys (`X-Idempotency-Key`) upon reconnect.

---

## 4. Verification & Definition of Done for `v2.0`

- [ ] All `pytest` unit + WebSocket Live integration tests pass (`100%`), expanded to cover WebSocket auth rejection, quota enforcement, Pydantic v2 tool schemas, ISA tag phonetic normalization, and `/healthz` + OTel `traceparent` headers.
- [ ] Pre-push secret scanner passes with **`0` leaked keys, passwords, or `.env` files**.
- [ ] Multi-stage non-root Docker image verified locally and deployed via WIF using an immutable `sha256:...` Artifact Registry digest.
