#!/bin/bash
# Makes what private eDNA pools need at Amazon: the storage, the rights and the description of the machine that checks a pool, and a key for the site's server that
# can do no more than keep pools there and start that machine. Run once, on a computer that is signed in to AWS as someone who may make buckets, roles and users.
# The key goes straight to the server and is never shown:
#
#   bash site/deploy/uploads-setup.sh BUCKET [REGION] | ssh SERVER "sudo sh -c 'umask 077; cat > /etc/datamine/uploads.env'"
#
# AWS_PROFILE says which sign-in to use. Safe to run again: it makes a new key and removes the old ones. At the end it tries the new key, without starting
# anything, and hands nothing over if a right is missing. Then fill worker/ in the bucket with uploads/worker.sh, and restart the site.
set -euo pipefail
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'   # Git Bash on Windows would change what looks like a folder in the settings below
bucket="${1:?usage: uploads-setup.sh BUCKET [REGION]}"; region="${2:-us-east-1}"; origin="${ORIGIN:-https://datamine.mycomap.org}"
user=datamine-uploads; role=datamine-upload-machine; template=datamine-upload; type=r7g.4xlarge; tag=Key=Project,Value=mycomap-datamine
if [ -t 1 ]; then echo "This would show the key. Send the output to the server, as the first lines of this script say." >&2; exit 64; fi
aws() { command aws --region "$region" "$@"; }
account=$(aws sts get-caller-identity --query Account --output text | tr -d '\r')

if ! aws s3api head-bucket --bucket "$bucket" >/dev/null 2>&1; then
  if [ "$region" = us-east-1 ]; then aws s3api create-bucket --bucket "$bucket" >&2
  else aws s3api create-bucket --bucket "$bucket" --create-bucket-configuration "LocationConstraint=$region" >&2; fi
fi
aws s3api put-public-access-block --bucket "$bucket" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true >&2
aws s3api put-bucket-encryption --bucket "$bucket" --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}' >&2
aws s3api put-bucket-tagging --bucket "$bucket" --tagging "TagSet=[{$tag}]" >&2
aws s3api put-bucket-lifecycle-configuration --bucket "$bucket" --lifecycle-configuration '{"Rules":[{"ID":"logs","Status":"Enabled","Filter":{"Prefix":"logs/"},"Expiration":{"Days":30}},
  {"ID":"parts","Status":"Enabled","Filter":{},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":1}}]}' >&2
aws s3api put-bucket-policy --bucket "$bucket" --policy "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"EncryptedConnectionsOnly\",\"Effect\":\"Deny\",\"Principal\":\"*\",\"Action\":\"s3:*\",
  \"Resource\":[\"arn:aws:s3:::$bucket\",\"arn:aws:s3:::$bucket/*\"],\"Condition\":{\"Bool\":{\"aws:SecureTransport\":\"false\"}}}]}" >&2
# The upload page sends files from the browser straight to the storage.
aws s3api put-bucket-cors --bucket "$bucket" --cors-configuration "{\"CORSRules\":[{\"AllowedOrigins\":[\"$origin\"],\"AllowedMethods\":[\"PUT\"],\"AllowedHeaders\":[\"*\"],\"MaxAgeSeconds\":3600}]}" >&2

# The machine may read the pools and its own programs, and write only states, reports and logs.
aws iam get-role --role-name "$role" >/dev/null 2>&1 || aws iam create-role --role-name "$role" --tags "$tag" \
  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >&2
aws iam put-role-policy --role-name "$role" --policy-name pools --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[
  {\"Effect\":\"Allow\",\"Action\":\"s3:ListBucket\",\"Resource\":\"arn:aws:s3:::$bucket\"},
  {\"Effect\":\"Allow\",\"Action\":\"s3:GetObject\",\"Resource\":[\"arn:aws:s3:::$bucket/uploads/*\",\"arn:aws:s3:::$bucket/worker/*\",\"arn:aws:s3:::$bucket/references/*\"]},
  {\"Effect\":\"Allow\",\"Action\":\"s3:PutObject\",\"Resource\":[\"arn:aws:s3:::$bucket/uploads/*/status.json\",\"arn:aws:s3:::$bucket/uploads/*/report/*\",\"arn:aws:s3:::$bucket/logs/*\"]}]}" >&2
if ! aws iam get-instance-profile --instance-profile-name "$role" >/dev/null 2>&1; then
  aws iam create-instance-profile --instance-profile-name "$role" >&2
  aws iam add-role-to-instance-profile --instance-profile-name "$role" --role-name "$role" >&2
  aws iam wait instance-profile-exists --instance-profile-name "$role"
fi

# Nobody can sign in to the machine: it has no key and answers nothing from outside. It removes itself when it shuts down.
network=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text | tr -d '\r')
group=$(aws ec2 describe-security-groups --filters "Name=group-name,Values=$role" "Name=vpc-id,Values=$network" --query 'SecurityGroups[0].GroupId' --output text | tr -d '\r')
[ "$group" != None ] || group=$(aws ec2 create-security-group --group-name "$role" --description "Checks eDNA pools. Nothing comes in" --vpc-id "$network" \
  --tag-specifications "ResourceType=security-group,Tags=[{$tag}]" --query GroupId --output text | tr -d '\r')
# The network is named here, because the key may only use what this description names. The machine needs a public address to reach the storage.
zones=$(aws ec2 describe-instance-type-offerings --location-type availability-zone --filters "Name=instance-type,Values=$type" --query 'InstanceTypeOfferings[].Location' --output text | tr -d '\r' | tr -s '\t ' ',,')
subnet=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$network" Name=default-for-az,Values=true "Name=availability-zone,Values=$zones" --query 'Subnets[0].SubnetId' --output text | tr -d '\r')
[ "$subnet" != None ] || { echo "No default network in $region has $type machines." >&2; exit 1; }
data="{\"ImageId\":\"resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64\",\"InstanceType\":\"$type\",\"InstanceInitiatedShutdownBehavior\":\"terminate\",
  \"IamInstanceProfile\":{\"Name\":\"$role\"},\"NetworkInterfaces\":[{\"DeviceIndex\":0,\"SubnetId\":\"$subnet\",\"Groups\":[\"$group\"],\"AssociatePublicIpAddress\":true,\"DeleteOnTermination\":true}],\"MetadataOptions\":{\"HttpTokens\":\"required\"},
  \"BlockDeviceMappings\":[{\"DeviceName\":\"/dev/xvda\",\"Ebs\":{\"VolumeSize\":200,\"VolumeType\":\"gp3\",\"Throughput\":500,\"Iops\":4000,\"Encrypted\":true,\"DeleteOnTermination\":true}}],
  \"TagSpecifications\":[{\"ResourceType\":\"instance\",\"Tags\":[{\"Key\":\"Project\",\"Value\":\"mycomap-datamine\"},{\"Key\":\"Name\",\"Value\":\"$template\"}]},{\"ResourceType\":\"volume\",\"Tags\":[{\"Key\":\"Project\",\"Value\":\"mycomap-datamine\"}]}]}"
if aws ec2 describe-launch-templates --launch-template-names "$template" >/dev/null 2>&1; then
  new=$(aws ec2 create-launch-template-version --launch-template-name "$template" --launch-template-data "$data" --query LaunchTemplateVersion.VersionNumber --output text | tr -d '\r')
  aws ec2 modify-launch-template --launch-template-name "$template" --default-version "$new" >&2
else
  aws ec2 create-launch-template --launch-template-name "$template" --launch-template-data "$data" --tag-specifications "ResourceType=launch-template,Tags=[{$tag}]" >&2
fi
template_id=$(aws ec2 describe-launch-templates --launch-template-names "$template" --query 'LaunchTemplates[0].LaunchTemplateId' --output text | tr -d '\r')

# The server's key: the pools, and the references that name them (it can't change the programs in worker/), and one kind of machine as the description above has it.
aws iam get-user --user-name "$user" >/dev/null 2>&1 || aws iam create-user --user-name "$user" --tags "$tag" >/dev/null
aws iam put-user-policy --user-name "$user" --policy-name pools --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[
  {\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:PutObject\",\"s3:DeleteObject\"],\"Resource\":\"arn:aws:s3:::$bucket/uploads/*\"},
  {\"Effect\":\"Allow\",\"Action\":[\"s3:PutObject\",\"s3:DeleteObject\"],\"Resource\":\"arn:aws:s3:::$bucket/references/*\"},
  {\"Effect\":\"Allow\",\"Action\":\"s3:ListBucket\",\"Resource\":\"arn:aws:s3:::$bucket\",\"Condition\":{\"StringLike\":{\"s3:prefix\":\"uploads/*\"}}},
  {\"Effect\":\"Allow\",\"Action\":\"ec2:RunInstances\",\"Resource\":\"arn:aws:ec2:$region:$account:instance/*\",\"Condition\":{\"StringEquals\":{\"ec2:InstanceType\":\"$type\"},\"ArnEquals\":{\"ec2:LaunchTemplate\":\"arn:aws:ec2:$region:$account:launch-template/$template_id\"}}},
  {\"Effect\":\"Allow\",\"Action\":\"ec2:RunInstances\",\"NotResource\":\"arn:aws:ec2:$region:$account:instance/*\",\"Condition\":{\"Bool\":{\"ec2:IsLaunchTemplateResource\":\"true\"},\"ArnEquals\":{\"ec2:LaunchTemplate\":\"arn:aws:ec2:$region:$account:launch-template/$template_id\"}}},
  {\"Effect\":\"Allow\",\"Action\":\"ec2:CreateTags\",\"Resource\":\"arn:aws:ec2:$region:$account:*/*\",\"Condition\":{\"StringEquals\":{\"ec2:CreateAction\":\"RunInstances\"}}},
  {\"Effect\":\"Allow\",\"Action\":\"ssm:GetParameters\",\"Resource\":\"arn:aws:ssm:$region::parameter/aws/service/ami-amazon-linux-latest/*\"},
  {\"Effect\":\"Allow\",\"Action\":\"iam:PassRole\",\"Resource\":\"arn:aws:iam::$account:role/$role\",\"Condition\":{\"StringEquals\":{\"iam:PassedToService\":\"ec2.amazonaws.com\"}}}]}" >&2
for old in $(aws iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId' --output text | tr -d '\r'); do
  aws iam delete-access-key --user-name "$user" --access-key-id "$old" >&2
done
read -r id secret < <(aws iam create-access-key --user-name "$user" --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text | tr -d '\r')
[ -n "$secret" ] || { echo "AWS gave no key" >&2; exit 1; }

# A new key takes some seconds to work everywhere. A dry run asks for the rights and starts nothing: with them, the answer is DryRunOperation.
as_server() { env -u AWS_PROFILE -u AWS_SESSION_TOKEN AWS_ACCESS_KEY_ID="$id" AWS_SECRET_ACCESS_KEY="$secret" aws --region "$region" "$@" 2>&1; }
said=""
for _ in $(seq 12); do
  sleep "${WAIT:-10}"
  said=$(as_server ec2 run-instances --launch-template "LaunchTemplateName=$template" --count 1 --dry-run || true)
  case "$said" in *DryRunOperation*) break ;; esac
done
case "$said" in *DryRunOperation*) ;; *) echo "The new key can't start the machine: $said" >&2; exit 1 ;; esac
said=$(as_server ec2 run-instances --launch-template "LaunchTemplateName=$template" --instance-type m7g.large --count 1 --dry-run || true)
case "$said" in *UnauthorizedOperation*) ;; *) echo "The new key can start other machines too: $said" >&2; exit 1 ;; esac
as_server s3api list-objects-v2 --bucket "$bucket" --prefix uploads/ --max-keys 1 >/dev/null || { echo "The new key can't read the storage" >&2; exit 1; }
printf 'DATAMINE_UPLOADS_BUCKET=%s\nDATAMINE_UPLOADS_REGION=%s\nDATAMINE_UPLOADS_KEY=%s\nDATAMINE_UPLOADS_SECRET=%s\nDATAMINE_UPLOADS_TEMPLATE=%s\n' "$bucket" "$region" "$id" "$secret" "$template"
echo "Done: s3://$bucket, the machine $template ($type), and a new key for $user" >&2
