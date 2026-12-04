#!/usr/bin/env bash
set -euo pipefail

# SitePulse Voice Copilot — Phase 2 GCP Provisioning & Cloud Run Deploy (antig-495215)
PROJECT_ID="${PROJECT_ID:-antig-495215}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-sitepulse-copilot}"
SQL_INSTANCE="${SQL_INSTANCE:-sitepulse-pg}"       # Or set to existing "cafe-companion-db"
CREATE_SQL_INSTANCE="${CREATE_SQL_INSTANCE:-true}" # Set "false" when reusing cafe-companion-db
FIRESTORE_DB="${FIRESTORE_DB:-sitepulse-db}"      # Single-region us-central1 Firestore DB (or "(default)")
DB_NAME="${DB_NAME:-sitepulse}"
DB_USER="${DB_USER:-sitepulse}"
REPO_NAME="${REPO_NAME:-cloud-run-source-deploy}"
SA_NAME="${SA_NAME:-sitepulse-copilot-sa}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
CLOUD_SQL_CONN="${PROJECT_ID}:${REGION}:${SQL_INSTANCE}"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"

gcloud config set project "${PROJECT_ID}"
gcloud services enable \
  cloudresourcemanager.googleapis.com \
  run.googleapis.com \
  aiplatform.googleapis.com \
  sqladmin.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  iam.googleapis.com

if [ "${CREATE_SQL_INSTANCE}" = "true" ]; then
  if ! gcloud sql instances describe "${SQL_INSTANCE}" >/dev/null 2>&1; then
    gcloud sql instances create "${SQL_INSTANCE}" \
      --database-version=POSTGRES_15 \
      --tier=db-f1-micro \
      --region="${REGION}"
  fi
fi

gcloud sql databases describe "${DB_NAME}" --instance="${SQL_INSTANCE}" >/dev/null 2>&1 || \
  gcloud sql databases create "${DB_NAME}" --instance="${SQL_INSTANCE}"

if [ -z "${DB_PASSWORD:-}" ]; then
  DB_PASSWORD="$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 24)"
fi

if ! gcloud sql users list --instance="${SQL_INSTANCE}" --format="value(name)" | grep -qx "${DB_USER}"; then
  gcloud sql users create "${DB_USER}" --instance="${SQL_INSTANCE}" --password="${DB_PASSWORD}"
else
  gcloud sql users set-password "${DB_USER}" --instance="${SQL_INSTANCE}" --password="${DB_PASSWORD}"
fi

if ! gcloud secrets describe sitepulse-db-password >/dev/null 2>&1; then
  printf '%s' "${DB_PASSWORD}" | gcloud secrets create sitepulse-db-password --data-file=-
else
  printf '%s' "${DB_PASSWORD}" | gcloud secrets versions add sitepulse-db-password --data-file=-
fi

if [ "${FIRESTORE_DB}" != "(default)" ]; then
  gcloud firestore databases describe --database="${FIRESTORE_DB}" >/dev/null 2>&1 || \
    gcloud firestore databases create --database="${FIRESTORE_DB}" --location="${REGION}" --type=firestore-native
fi

gcloud iam service-accounts describe "${SA_EMAIL}" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "${SA_NAME}" --display-name="SitePulse Cloud Run SA"

for ROLE in roles/aiplatform.user roles/datastore.user roles/cloudsql.client roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" >/dev/null
done

gcloud builds submit --config cloudbuild.yaml \
  --substitutions="_REGION=${REGION},_REPO=${REPO_NAME},_SERVICE=${SERVICE_NAME},_TAG=latest" .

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
  --set-env-vars="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},GEMINI_LIVE_MODEL=gemini-live-2.5-flash-native-audio,CLOUD_SQL_CONNECTION_NAME=${CLOUD_SQL_CONN},DB_USER=${DB_USER},DB_NAME=${DB_NAME},USE_FIRESTORE=true,FIRESTORE_DATABASE=${FIRESTORE_DB},ALLOW_LOCAL_FALLBACK=false" \
  --set-secrets="DB_PASSWORD=sitepulse-db-password:latest"
