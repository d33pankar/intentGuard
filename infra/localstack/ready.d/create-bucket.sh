#!/bin/bash
# LocalStack READY hook (ADR-0013): make sure the raw-object bucket exists.
# Runs on every start; with persistence the bucket is usually there already.
# Plain AWS CLI against the local gateway: `awslocal` is deprecated, and its
# replacement (`lstk aws`) is a host tool that the image does not ship.
set -euo pipefail

bucket="${IG_S3_BUCKET:-intentguard}"
region="${IG_S3_REGION:-us-east-1}"
# LocalStack accepts any credentials; `test` maps to its default account, as in the app.
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test
s3api=(aws --endpoint-url=http://localhost:4566 --region "$region" s3api)

if "${s3api[@]}" head-bucket --bucket "$bucket" >/dev/null 2>&1; then
  echo "bucket $bucket already exists"
  exit 0
fi

if [ "$region" = "us-east-1" ]; then
  "${s3api[@]}" create-bucket --bucket "$bucket" >/dev/null
else
  "${s3api[@]}" create-bucket --bucket "$bucket" \
    --create-bucket-configuration "LocationConstraint=$region" >/dev/null
fi
echo "created bucket $bucket in $region"
