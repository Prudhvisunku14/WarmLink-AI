#!/usr/bin/env bash
# WarmLink AI - Demo Mode with the SIMULATED relief board stored in Amazon DynamoDB (Linux / macOS)
#   bash start_demo_aws.sh          AWS cloud: your own AWS sign-in and the stack from tools/deploy_aws_demo.py
#   bash start_demo_aws.sh local    official DynamoDB Local emulator in Docker (NOT the AWS cloud)
#   bash start_demo_aws.sh local 9000   another port
set -e
cd "$(dirname "$0")"
MODE="${1:-aws}"; PORT="${2:-8081}"
OPEN="--open"; [ -n "$WARMLINK_NO_OPEN" ] && OPEN=""
[ -x ".venv/bin/python" ] || bash ./setup.sh
.venv/bin/python -c "import boto3" 2>/dev/null || .venv/bin/python -m pip install -r requirements-aws.txt
export WARMLINK_AWS_ENABLE=yes
export WARMLINK_AWS_REGION="${WARMLINK_AWS_REGION:-ap-south-1}"
export WARMLINK_TABLE_PREFIX="${WARMLINK_TABLE_PREFIX:-warmlink-demo}"
if [ "$MODE" = "local" ]; then
  export WARMLINK_DDB_ENDPOINT=http://127.0.0.1:8000
  unset WARMLINK_AUDIT_FUNCTION
  docker start warmlink-ddb-local >/dev/null 2>&1 || {
    docker run -d --name warmlink-ddb-local -p 127.0.0.1:8000:8000 amazon/dynamodb-local:latest -jar DynamoDBLocal.jar -sharedDb -inMemory
    sleep 4; }
  echo "MODE: DynamoDB LOCAL EMULATOR (not the AWS cloud)"
else
  export WARMLINK_AUDIT_FUNCTION="${WARMLINK_AUDIT_FUNCTION:-warmlink-demo-audit}"
  echo "MODE: AWS cloud, Region $WARMLINK_AWS_REGION, table ${WARMLINK_TABLE_PREFIX}-data"
fi
echo "Starting WarmLink AI in DEMO MODE with the board in DynamoDB on http://localhost:$PORT"
exec .venv/bin/python -X utf8 run.py --demo --aws-board --port "$PORT" $OPEN
