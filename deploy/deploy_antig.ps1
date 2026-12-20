param(
    [string]$ProjectId = "antig-495215",
    [string]$Region = "us-central1",
    [string]$ServiceName = "sitepulse-copilot",
    [string]$SqlInstance = "sitepulse-pg",
    [switch]$ReuseExistingSql,
    [string]$FirestoreDb = "sitepulse-db",
    [string]$RepoName = "cloud-run-source-deploy",
    [string]$DbPassword = ""
)

$ErrorActionPreference = "Continue"
$SaName = "sitepulse-copilot-sa"
$SaEmail = "$SaName@$ProjectId.iam.gserviceaccount.com"
$CloudSqlConn = "${ProjectId}:${Region}:${SqlInstance}"
$ImageUri = "${Region}-docker.pkg.dev/${ProjectId}/${RepoName}/${ServiceName}:latest"

gcloud --quiet config set project $ProjectId
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
gcloud --quiet services enable cloudresourcemanager.googleapis.com run.googleapis.com aiplatform.googleapis.com sqladmin.googleapis.com firestore.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com iam.googleapis.com
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $ReuseExistingSql) {
    gcloud --quiet sql instances describe $SqlInstance 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        gcloud --quiet sql instances create $SqlInstance --database-version=POSTGRES_15 --tier=db-f1-micro --region=$Region
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

gcloud --quiet sql databases describe sitepulse --instance=$SqlInstance 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    gcloud --quiet sql databases create sitepulse --instance=$SqlInstance
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ([string]::IsNullOrWhiteSpace($DbPassword)) {
    $bytes = New-Object byte[] 18
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $DbPassword = [Convert]::ToBase64String($bytes) -replace '[^a-zA-Z0-9]', 'A'
}

$existingUsers = gcloud --quiet sql users list --instance=$SqlInstance --format="value(name)"
if ($existingUsers -contains "sitepulse") {
    gcloud --quiet sql users set-password sitepulse --instance=$SqlInstance --password=$DbPassword
} else {
    gcloud --quiet sql users create sitepulse --instance=$SqlInstance --password=$DbPassword
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$tmpSecret = [System.IO.Path]::GetTempFileName()
[System.IO.File]::WriteAllText($tmpSecret, $DbPassword)
try {
    gcloud --quiet secrets describe sitepulse-db-password 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        gcloud --quiet secrets create sitepulse-db-password --data-file=$tmpSecret
    } else {
        gcloud --quiet secrets versions add sitepulse-db-password --data-file=$tmpSecret
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Remove-Item $tmpSecret -Force -ErrorAction SilentlyContinue
}

if ($FirestoreDb -ne "(default)") {
    gcloud --quiet firestore databases describe --database=$FirestoreDb 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        gcloud --quiet firestore databases create --database=$FirestoreDb --location=$Region --type=firestore-native
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

gcloud --quiet iam service-accounts describe $SaEmail 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    gcloud --quiet iam service-accounts create $SaName --display-name="SitePulse Cloud Run SA"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

foreach ($role in @("roles/aiplatform.user", "roles/datastore.user", "roles/cloudsql.client", "roles/secretmanager.secretAccessor")) {
    gcloud --quiet projects add-iam-policy-binding $ProjectId --member="serviceAccount:$SaEmail" --role=$role | Out-Null
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

gcloud --quiet builds submit --config cloudbuild.yaml --substitutions="_REGION=$Region,_REPO=$RepoName,_SERVICE=$ServiceName,_TAG=latest" .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

gcloud --quiet run deploy $ServiceName `
    --image=$ImageUri `
    --region=$Region `
    --platform=managed `
    --service-account=$SaEmail `
    --allow-unauthenticated `
    --session-affinity `
    --timeout=3600 `
    --min-instances=1 `
    --max-instances=10 `
    --cpu=2 `
    --memory=1Gi `
    --add-cloudsql-instances=$CloudSqlConn `
    --set-env-vars="GOOGLE_CLOUD_PROJECT=$ProjectId,GOOGLE_CLOUD_LOCATION=$Region,GEMINI_LIVE_MODEL=gemini-live-2.5-flash-native-audio,CLOUD_SQL_CONNECTION_NAME=$CloudSqlConn,DB_USER=sitepulse,DB_NAME=sitepulse,USE_FIRESTORE=true,FIRESTORE_DATABASE=$FirestoreDb,ALLOW_LOCAL_FALLBACK=false" `
    --set-secrets="DB_PASSWORD=sitepulse-db-password:latest"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
