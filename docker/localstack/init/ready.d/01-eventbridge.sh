#!/bin/bash
# Creates the event bus, a debug queue and a rule routing all OrderSense events to it. Idempotent.
set -u
BUS=ordersense-events
QUEUE=ordersense-events-debug
RULE=ordersense-all-events

awslocal events create-event-bus --name "$BUS" >/dev/null 2>&1 || true
QUEUE_URL=$(awslocal sqs create-queue --queue-name "$QUEUE" --query QueueUrl --output text)
QUEUE_ARN=$(awslocal sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)
awslocal events put-rule --name "$RULE" --event-bus-name "$BUS" \
  --event-pattern '{"source":["ordersense.orders"]}' >/dev/null
awslocal events put-targets --rule "$RULE" --event-bus-name "$BUS" \
  --targets "Id"="debug-queue","Arn"="$QUEUE_ARN" >/dev/null
echo "ordersense: event bus '$BUS' -> rule '$RULE' -> queue '$QUEUE' ready"
