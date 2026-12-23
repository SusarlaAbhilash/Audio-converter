#!/usr/bin/env bash
set -euo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID to your Google Cloud project ID}"
: "${STUDIOVOICE_GCS_BUCKET:?Set a globally unique private Cloud Storage bucket name}"

GCP_REGION="${GCP_REGION:-asia-south1}"
API_SA_NAME="${STUDIOVOICE_API_SA:-studiovoice-api}"
GPU_SA_NAME="${STUDIOVOICE_GPU_SA:-studiovoice-gpu}"
TOPIC="${STUDIOVOICE_MEDIA_TOPIC:-studiovoice-media-jobs}"
SUBSCRIPTION="${STUDIOVOICE_MEDIA_SUBSCRIPTION:-studiovoice-media-worker}"

API_SA="${API_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
GPU_SA="${GPU_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$GCP_PROJECT_ID"
gcloud services enable \
  compute.googleapis.com \
  run.googleapis.com \
  storage.googleapis.com \
  pubsub.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com \
  iam.googleapis.com

if ! gcloud storage buckets describe "gs://$STUDIOVOICE_GCS_BUCKET" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$STUDIOVOICE_GCS_BUCKET" \
    --project="$GCP_PROJECT_ID" --location="$GCP_REGION" \
    --uniform-bucket-level-access --public-access-prevention
fi
gcloud storage buckets update "gs://$STUDIOVOICE_GCS_BUCKET" --versioning

if ! gcloud pubsub topics describe "$TOPIC" >/dev/null 2>&1; then
  gcloud pubsub topics create "$TOPIC"
fi
if ! gcloud pubsub subscriptions describe "$SUBSCRIPTION" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$SUBSCRIPTION" \
    --topic="$TOPIC" --message-retention-duration=7d \
    --ack-deadline=600 --expiration-period=never
fi

for sa in "$API_SA_NAME" "$GPU_SA_NAME"; do
  if ! gcloud iam service-accounts describe "${sa}@${GCP_PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gcloud iam service-accounts create "$sa" --display-name="StudioVoice $sa"
  fi
done

gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$API_SA" --role="roles/storage.objectAdmin"
gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$GPU_SA" --role="roles/storage.objectAdmin"

gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member="serviceAccount:$API_SA" --role="roles/pubsub.publisher" --quiet
gcloud pubsub subscriptions add-iam-policy-binding "$SUBSCRIPTION" \
  --member="serviceAccount:$GPU_SA" --role="roles/pubsub.subscriber" --quiet

echo
echo "StudioVoice GCP foundation is ready."
echo "Project: $GCP_PROJECT_ID"
echo "Region: $GCP_REGION"
echo "Private bucket: gs://$STUDIOVOICE_GCS_BUCKET"
echo "Pub/Sub topic: $TOPIC"
echo "Pub/Sub subscription: $SUBSCRIPTION"
echo "API service account: $API_SA"
echo "GPU worker service account: $GPU_SA"
echo
echo "Next, build/deploy the API and speech containers, then provision a private GPU VM."
echo "Do not grant allUsers access to the bucket, topic, subscription, or worker ports."
