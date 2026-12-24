#!/bin/bash
# Makes the private storage for the second copy of the backups, and a key that can only add files to it. Run once, on a computer that is signed
# in to AWS as someone who may make buckets and users. The key goes straight to the server and is never shown:
#
#   bash site/deploy/offsite-setup.sh BUCKET [REGION] | ssh SERVER "sudo sh -c 'umask 077; cat > /etc/datamine/offsite.env'"
#
# AWS_PROFILE says which sign-in to use. Safe to run again: it makes a new key and removes the old ones.
set -euo pipefail
bucket="${1:?usage: offsite-setup.sh BUCKET [REGION]}"; region="${2:-us-east-1}"; user=datamine-offsite
if [ -t 1 ]; then echo "This would show the key. Send the output to the server, as the first lines of this script say." >&2; exit 64; fi
aws() { command aws --region "$region" "$@"; }

if ! aws s3api head-bucket --bucket "$bucket" >/dev/null 2>&1; then
  if [ "$region" = us-east-1 ]; then aws s3api create-bucket --bucket "$bucket" >&2
  else aws s3api create-bucket --bucket "$bucket" --create-bucket-configuration "LocationConstraint=$region" >&2; fi
fi
aws s3api put-public-access-block --bucket "$bucket" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true >&2
aws s3api put-bucket-encryption --bucket "$bucket" --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}' >&2
aws s3api put-bucket-tagging --bucket "$bucket" --tagging 'TagSet=[{Key=Project,Value=mycomap-datamine}]' >&2
# S3 deletes at the midnight after this many days, so 13 comes to the two weeks that the search page promises.
aws s3api put-bucket-lifecycle-configuration --bucket "$bucket" --lifecycle-configuration \
  '{"Rules":[{"ID":"two-weeks","Status":"Enabled","Filter":{},"Expiration":{"Days":13},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":1}}]}' >&2
aws s3api put-bucket-policy --bucket "$bucket" --policy "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"EncryptedConnectionsOnly\",\"Effect\":\"Deny\",\"Principal\":\"*\",\"Action\":\"s3:*\",
  \"Resource\":[\"arn:aws:s3:::$bucket\",\"arn:aws:s3:::$bucket/*\"],\"Condition\":{\"Bool\":{\"aws:SecureTransport\":\"false\"}}}]}" >&2

aws iam get-user --user-name "$user" >/dev/null 2>&1 || aws iam create-user --user-name "$user" --tags Key=Project,Value=mycomap-datamine >/dev/null
# Only new files: S3 refuses a write without If-None-Match, and with it one to a name that is taken.
aws iam put-user-policy --user-name "$user" --policy-name add-backups --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"s3:PutObject\",
  \"Resource\":\"arn:aws:s3:::$bucket/*\",\"Condition\":{\"Null\":{\"s3:if-none-match\":\"false\"}}}]}" >&2
for old in $(aws iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId' --output text | tr -d '\r'); do
  aws iam delete-access-key --user-name "$user" --access-key-id "$old" >&2
done
read -r id secret < <(aws iam create-access-key --user-name "$user" --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text | tr -d '\r')
[ -n "$secret" ] || { echo "AWS gave no key" >&2; exit 1; }
printf 'DATAMINE_OFFSITE_BUCKET=%s\nDATAMINE_OFFSITE_REGION=%s\nDATAMINE_OFFSITE_KEY=%s\nDATAMINE_OFFSITE_SECRET=%s\n' "$bucket" "$region" "$id" "$secret"
echo "Done: s3://$bucket, files kept two weeks, and a new key for $user" >&2
