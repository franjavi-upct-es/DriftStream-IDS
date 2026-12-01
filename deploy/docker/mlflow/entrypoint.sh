# deploy/docker/mlflow/entrypoint.sh
# MLflow tracking server + model registry: SQLite backend and a local
# artefact volume, served over HTTP so clients upload artefacts through
# the server (no shared filesystem needed). Run as: bash entrypoint.sh
set -euo pipefail

mkdir -p /mlflow/artifacts
# The GenAI job runner (a pool of huey consumers, ~2 GB) is not needed for
# tracking and the model registry.
export MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false
exec mlflow server \
  --host 0.0.0.0 \
  --port 5000 \
  --backend-store-uri sqlite:////mlflow/mlflow.db \
  --artifacts-destination /mlflow/artifacts \
  --serve-artifacts \
  --allowed-hosts "localhost:*,127.0.0.1:*,mlflow:*" \
  --workers 1
