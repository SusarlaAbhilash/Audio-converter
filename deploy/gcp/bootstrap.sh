#!/usr/bin/env bash
set -euo pipefail

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID to your Google Cloud project ID}"
: "${STUDIOVOICE_GCS_BUCKET:?Set a globally unique private Cloud Storage bucket name}"

GCP_REGION="${GCP_REGION:-asia-south1}"
API_SA_NAME="${STUDIOVOICE_API_SA:-studiovoice-api}"
GPU_SA_NAME="${STUDIOVOICE_GPU_SA:-studiovoice-gpu}"
SPEECH_SA_NAME="${STUDIOVOICE_SPEECH_SA:-studiovoice-speech}"
CONVENTIONAL_SA_NAME="${STUDIOVOICE_CONVENTIONAL_SA:-studiovoice-conventional}"
REGISTRY_NAME="studiovoice"
TOPIC="${STUDIOVOICE_MEDIA_TOPIC:-studiovoice-media-jobs}"
SUBSCRIPTION="${STUDIOVOICE_MEDIA_SUBSCRIPTION:-studiovoice-media-worker}"
VIDEO_SUBSCRIPTION="${STUDIOVOICE_VIDEO_SUBSCRIPTION:-studiovoice-video-worker}"
CONVENTIONAL_SUBSCRIPTION="${STUDIOVOICE_CONVENTIONAL_SUBSCRIPTION:-studiovoice-conventional-worker}"
AUDIO_SUBSCRIPTION="${STUDIOVOICE_AUDIO_SUBSCRIPTION:-studiovoice-audio-worker}"

API_SA="${API_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
GPU_SA="${GPU_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
SPEECH_SA="${SPEECH_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
CONVENTIONAL_SA="${CONVENTIONAL_SA_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$GCP_PROJECT_ID"
gcloud services enable \
  compute.googleapis.com \
  run.googleapis.com \
  storage.googleapis.com \
  pubsub.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  secretmanager.googleapis.com \
  iam.googleapis.com \
  identitytoolkit.googleapis.com \
  firebase.googleapis.com \
  firestore.googleapis.com

if ! gcloud artifacts repositories describe "$REGISTRY_NAME" --location="$GCP_REGION" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$REGISTRY_NAME" \
    --repository-format=docker --location="$GCP_REGION" \
    --description="StudioVoice service images"
fi

if ! gcloud storage buckets describe "gs://$STUDIOVOICE_GCS_BUCKET" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$STUDIOVOICE_GCS_BUCKET" \
    --project="$GCP_PROJECT_ID" --location="$GCP_REGION" \
    --uniform-bucket-level-access --public-access-prevention
fi
gcloud storage buckets update "gs://$STUDIOVOICE_GCS_BUCKET" --no-versioning --clear-soft-delete --cors-file=deploy/gcp/cors.json

if ! gcloud pubsub topics describe "$TOPIC" >/dev/null 2>&1; then
  gcloud pubsub topics create "$TOPIC"
fi
if ! gcloud pubsub subscriptions describe "$SUBSCRIPTION" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$SUBSCRIPTION" \
    --topic="$TOPIC" --message-retention-duration=7d \
    --ack-deadline=600 --expiration-period=never
fi
if ! gcloud pubsub subscriptions describe "$VIDEO_SUBSCRIPTION" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$VIDEO_SUBSCRIPTION" \
    --topic="$TOPIC" --message-retention-duration=7d \
    --ack-deadline=600 --expiration-period=never
fi

if ! gcloud pubsub subscriptions describe "$CONVENTIONAL_SUBSCRIPTION" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$CONVENTIONAL_SUBSCRIPTION" \
    --topic="$TOPIC" --message-retention-duration=7d \
    --ack-deadline=600 --expiration-period=never
fi
if ! gcloud pubsub subscriptions describe "$AUDIO_SUBSCRIPTION" >/dev/null 2>&1; then
  gcloud pubsub subscriptions create "$AUDIO_SUBSCRIPTION" \
    --topic="$TOPIC" --message-retention-duration=7d \
    --ack-deadline=600 --expiration-period=never
fi

if ! gcloud firestore databases describe --database="(default)" >/dev/null 2>&1; then
  gcloud firestore databases create \
    --database="(default)" --location="$GCP_REGION" --edition=standard --type=firestore-native
fi

for sa in "$API_SA_NAME" "$GPU_SA_NAME" "$SPEECH_SA_NAME" "$CONVENTIONAL_SA_NAME"; do
  if ! gcloud iam service-accounts describe "${sa}@${GCP_PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gcloud iam service-accounts create "$sa" --display-name="StudioVoice $sa"
  fi
done

gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" \
  --member="serviceAccount:$API_SA" --role="roles/firebaseauth.viewer" --quiet

# Firestore database access for API and both durable background workers.
for sa in "$API_SA" "$GPU_SA" "$CONVENTIONAL_SA" "$SPEECH_SA"; do
  gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" \
    --member="serviceAccount:$sa" --role="roles/datastore.user" --quiet
done

gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$API_SA" --role="roles/storage.objectAdmin"
gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$GPU_SA" --role="roles/storage.objectAdmin"
gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$CONVENTIONAL_SA" --role="roles/storage.objectAdmin"
gcloud storage buckets add-iam-policy-binding "gs://$STUDIOVOICE_GCS_BUCKET" \
  --member="serviceAccount:$SPEECH_SA" --role="roles/storage.objectAdmin"

gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member="serviceAccount:$API_SA" --role="roles/pubsub.publisher" --quiet
gcloud pubsub subscriptions add-iam-policy-binding "$SUBSCRIPTION" \
  --member="serviceAccount:$GPU_SA" --role="roles/pubsub.subscriber" --quiet
gcloud pubsub subscriptions add-iam-policy-binding "$VIDEO_SUBSCRIPTION" \
  --member="serviceAccount:$GPU_SA" --role="roles/pubsub.subscriber" --quiet

gcloud pubsub subscriptions add-iam-policy-binding "$CONVENTIONAL_SUBSCRIPTION" \
  --member="serviceAccount:$CONVENTIONAL_SA" --role="roles/pubsub.subscriber" --quiet
gcloud pubsub subscriptions add-iam-policy-binding "$AUDIO_SUBSCRIPTION" \
  --member="serviceAccount:$SPEECH_SA" --role="roles/pubsub.subscriber" --quiet
gcloud pubsub topics add-iam-policy-binding "$TOPIC" \
  --member="serviceAccount:$SPEECH_SA" --role="roles/pubsub.publisher" --quiet


# The API identity signs short-lived V4 URLs after verifying a user's ownership.
gcloud iam service-accounts add-iam-policy-binding "$API_SA" \
  --member="serviceAccount:$API_SA" \
  --role="roles/iam.serviceAccountTokenCreator" --quiet

gcloud artifacts repositories add-iam-policy-binding "$REGISTRY_NAME" \
  --location="$GCP_REGION" --member="serviceAccount:$GPU_SA" \
  --role="roles/artifactregistry.reader" --quiet
gcloud artifacts repositories add-iam-policy-binding "$REGISTRY_NAME" \
  --location="$GCP_REGION" --member="serviceAccount:$SPEECH_SA" \
  --role="roles/artifactregistry.reader" --quiet
gcloud artifacts repositories add-iam-policy-binding "$REGISTRY_NAME" \
  --location="$GCP_REGION" --member="serviceAccount:$CONVENTIONAL_SA" \
  --role="roles/artifactregistry.reader" --quiet

echo
echo "StudioVoice GCP foundation is ready."
echo "Project: $GCP_PROJECT_ID"
echo "Region: $GCP_REGION"
echo "Private bucket: gs://$STUDIOVOICE_GCS_BUCKET"
echo "Pub/Sub topic: $TOPIC"
echo "Character worker subscription: $SUBSCRIPTION"
echo "Video worker subscription: $VIDEO_SUBSCRIPTION"
echo "Conventional worker subscription: $CONVENTIONAL_SUBSCRIPTION"
echo "Firestore database: (default)"
echo "API service account: $API_SA"
echo "GPU worker service account: $GPU_SA"
echo "Speech worker service account: $SPEECH_SA"
echo "Conventional worker service account: $CONVENTIONAL_SA"
echo "Artifact Registry repository: $REGISTRY_NAME"
echo
echo "Next, build/deploy the API and speech containers, then provision a private GPU VM."
echo "Do not grant allUsers access to the bucket, topic, subscription, or worker ports."

if [[ "${STUDIOVOICE_APPLY_TEMP_LIFECYCLE:-false}" == "true" ]]; then
  echo "Applying the temporary production clip lifecycle rule (this replaces the bucket lifecycle configuration)."
  gcloud storage buckets update "gs://$STUDIOVOICE_GCS_BUCKET" --lifecycle-file=deploy/gcp/temp-lifecycle.json
else
  echo "Temporary clip lifecycle not changed. Review existing lifecycle rules, then optionally run:"
  echo "gcloud storage buckets update gs://$STUDIOVOICE_GCS_BUCKET --lifecycle-file=deploy/gcp/temp-lifecycle.json"
fi
