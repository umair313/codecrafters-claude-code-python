#!/bin/bash
#
# Deploy script for the apple service
# Deploys to production and reports the version

set -e

# Get the version from pyproject.toml
VERSION=$(grep -m1 'version = ' pyproject.toml | sed 's/version = "\(.*\)"/\1/')

echo "Deploying apple service version: $VERSION"

# Simulate deployment steps
echo "Building application..."
uv build

echo "Uploading to production..."
# This would normally push to a server or cloud platform

echo "Deployment complete!"
echo "Deployed version: $VERSION"
