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

## Step-by-Step Google Cloud Run Deployment (`gcloud` CLI)

### 1. Set Variables & Enable APIs
```bash
export PROJECT_ID="your-gcp-project-id"
export REGION="us-central1"
export SERVICE_NAME="sitepulse-copilot"
export SQL_INSTANCE="sitepulse-pg"
export REPO_NAME="sitepulse-repo"

gcloud config set project "${PROJECT_ID}"

gcloud services enable \
  run.googleapis.com \
  aiplatform.googleapis.com \
  sqladmin.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com
```

### 2. Provision Cloud SQL (PostgreSQL 15) & Initialize Schema
```bash
gcloud sql instances create "${SQL_INSTANCE}" \
  --database-version=POSTGRES_15 \
  --tier=db-f1-micro \
  --region="${REGION}"

gcloud sql databases create sitepulse --instance="${SQL_INSTANCE}"

gcloud sql users create sitepulse \
  --instance="${SQL_INSTANCE}" \
  --password="CHANGE_ME_STRONG_PASSWORD"

# Store DB password in Secret Manager
printf '%s' "CHANGE_ME_STRONG_PASSWORD" | gcloud secrets create sitepulse-db-password --data-file=-

# Run DDL + seed locally via Cloud SQL Auth Proxy (in another terminal: cloud-sql-proxy "${PROJECT_ID}:${REGION}:${SQL_INSTANCE}" --port=5432)
export DATABASE_URL="postgresql://sitepulse:CHANGE_ME_STRONG_PASSWORD@127.0.0.1:5432/sitepulse"
python database/init_db.py
```

### 3. Provision Cloud Firestore (Native Mode)
```bash
gcloud firestore databases create --location="${REGION}" --type=firestore-native

# Seed Firestore collections (aconex_tqs, shift_wiki)
export GOOGLE_CLOUD_PROJECT="${PROJECT_ID}"
python database/init_db.py
```

### 4. Configure Service Account IAM
```bash
export SA_EMAIL="${SERVICE_NAME}-sa@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud iam service-accounts create "${SERVICE_NAME}-sa" \
  --display-name="SitePulse Cloud Run Service Account"

for ROLE in roles/aiplatform.user roles/datastore.user roles/cloudsql.client roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}"
done
```

### 5. Build & Push Container Image to Artifact Registry
```bash
gcloud artifacts repositories create "${REPO_NAME}" \
  --repository-format=docker \
  --location="${REGION}"

export IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"

gcloud builds submit --tag "${IMAGE_URI}" .
```

### 6. Deploy to Cloud Run (Session Affinity & Long-Lived WebSockets)
```bash
export CLOUD_SQL_CONN="${PROJECT_ID}:${REGION}:${SQL_INSTANCE}"

gcloud run deploy "${SERVICE_NAME}" \
  --image="${IMAGE_URI}" \
  --region="${REGION}" \
  --platform=managed \
  --service-account="${SA_EMAIL}" \
  --allow-unauthenticated \
  --session-affinity \
  --timeout=3600 \
  --min-instances=1 \
  --max-instances=10 \
  --cpu=2 \
  --memory=1Gi \
  --add-cloudsql-instances="${CLOUD_SQL_CONN}" \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},GEMINI_LIVE_MODEL=gemini-2.5-flash,CLOUD_SQL_CONNECTION_NAME=${CLOUD_SQL_CONN},DB_USER=sitepulse,DB_NAME=sitepulse,USE_FIRESTORE=true,ALLOW_LOCAL_FALLBACK=false" \
  --set-secrets="DB_PASSWORD=sitepulse-db-password:latest"
```
