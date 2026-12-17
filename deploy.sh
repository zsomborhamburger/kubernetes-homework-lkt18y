#!/usr/bin/env bash
set -e

RELEASE_NAME="webapp"
NAMESPACE="lkt18y"
CHART_PATH="./helm/webapp"

if ! command -v helm >/dev/null 2>&1; then
    echo "Error: Helm is not installed. Please install Helm first."
    exit 1
fi

echo "Deploying/upgrading Helm release '${RELEASE_NAME}' in namespace '${NAMESPACE}'..."
helm upgrade --install "${RELEASE_NAME}" "${CHART_PATH}" \
    --namespace "${NAMESPACE}" \
    --create-namespace

echo ""
echo "Helm release status:"
helm status "${RELEASE_NAME}" -n "${NAMESPACE}"