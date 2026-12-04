# SitePulse Voice Copilot

Real-time, bidirectional voice-to-voice AI commissioning copilot for remote Process & Instrumentation (P&I) field engineers, powered by **Vertex AI Gemini Live API (`gemini-2.5-flash`)**, **FastAPI WebSockets**, **Cloud SQL (PostgreSQL)**, **Cloud Firestore**, and an **AudioWorklet WebAudio PWA**.

---

## Directory Structure

```text
VoiceAgent/
├── backend/
│   ├── __init__.py
│   ├── config.py                # GCP, Cloud SQL, Firestore & Live API configuration
│   ├── db.py                    # Async PostgreSQL (asyncpg) + Firestore repository (with local fallback)
│   ├── tools.py                 # Parallel tool schemas, router & strict ConfirmationGate
│   ├── main.py                  # FastAPI server + /ws/live bidirectional WebSocket bridge
│   ├── requirements.txt
│   └── tests/
│       ├── test_tools_and_guardrail.py
│       └── test_websocket_live.py
├── frontend/
│   ├── index.html               # Field Copilot PWA dashboard
│   ├── audio-processor.js       # AudioWorklet 16kHz 16-bit mono PCM capture
│   ├── manifest.json            # PWA manifest
│   ├── sw.js                    # PWA Service Worker
│   └── icon.svg
├── database/
│   ├── schema.sql               # PostgreSQL DDL (instruments, teamcenter_ecns, rulestream_ce_matrices, sap_inventory)
│   ├── seed.sql                 # Idempotent PostgreSQL seed script
│   ├── init_db.py               # Migration & seed CLI for PostgreSQL + Firestore
│   └── seed_data/               # CSV & JSON seed datasets
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .env.example
└── README.md
```

---

## Quick Start (Local Development)

1. **Create environment file:**
   ```bash
   cp .env.example .env
   # Set GOOGLE_CLOUD_PROJECT and authenticate ADC:
   gcloud auth application-default login
   ```
2. **Create virtual environment & install dependencies:**
   ```bash
   python -m venv .venv
   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
   # Linux/macOS: source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Run the FastAPI server:**
   ```bash
   uvicorn backend.main:app --host 0.0.0.0 --port 8080 --reload
   ```
   Open `http://localhost:8080` in Chrome or Edge.

---

## Docker Compose (App + PostgreSQL + Firestore Emulator)

```bash
docker compose up --build
```
- PostgreSQL auto-runs `database/schema.sql` and `database/seed.sql` on first start.
- Firestore Emulator starts on `localhost:8081` and is seeded automatically by `backend/db.py`.
- Application is available at `http://localhost:8080` (WebSocket endpoint: `ws://localhost:8080/ws/live`).

---

## Running the Local Test Harness

Verifies parallel tool routing, PostgreSQL/SQLite seed queries, the strict `"Haan, kar do"` write-back gate, bidirectional `/ws/live` 16kHz/24kHz PCM streaming, and VAD barge-in interruption handling:

```bash
pytest -v backend/tests
```

---

## Step-by-Step Google Cloud Run Deployment (`antig-495215`)

Automated deployment scripts are included in [`deploy/deploy_antig.ps1`](deploy/deploy_antig.ps1) and [`deploy/deploy_antig.sh`](deploy/deploy_antig.sh), along with [`cloudbuild.yaml`](cloudbuild.yaml).

### One-Command Deploy (PowerShell)
```powershell
# Create a dedicated Cloud SQL instance (sitepulse-pg) + named Firestore DB (sitepulse-db) in us-central1:
.\deploy\deploy_antig.ps1

# Or reuse existing Cloud SQL instance cafe-companion-db in us-central1:
.\deploy\deploy_antig.ps1 -SqlInstance cafe-companion-db -ReuseExistingSql
```

### Manual `gcloud` Steps
```bash
export PROJECT_ID="antig-495215"
export REGION="us-central1"
export SERVICE_NAME="sitepulse-copilot"
export SQL_INSTANCE="sitepulse-pg"
export FIRESTORE_DB="sitepulse-db"
export REPO_NAME="cloud-run-source-deploy"

gcloud config set project "${PROJECT_ID}"
gcloud services enable cloudresourcemanager.googleapis.com run.googleapis.com aiplatform.googleapis.com \
  sqladmin.googleapis.com firestore.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com iam.googleapis.com
```
- **Vertex AI Live Model:** `gemini-live-2.5-flash-native-audio` in `us-central1`.
- **Cloud SQL:** PostgreSQL 15 (`db-f1-micro` in `us-central1`), password stored in Secret Manager (`sitepulse-db-password`).
- **Cloud Firestore:** Native Mode (`sitepulse-db` in `us-central1`, or existing `(default)` in `asia-south1`).
- **Cloud Run Flags:** `--session-affinity --timeout=3600 --min-instances=1 --add-cloudsql-instances=antig-495215:us-central1:sitepulse-pg`.
