# deploy/docker/kafka/create-topics.sh
# Creates the base topics of ARCHITECTURE.md §13.3 (single partition,
# parity layout). Stream runs create their own run-scoped copies with the
# admin client (src/driftstream/deploy/kafka_io.py); these base topics are
# for manual inspection with the Kafka CLI. Must match
# src/driftstream/deploy/topics.py (checked by a unit test).
# Run as: bash create-topics.sh   (BOOTSTRAP defaults to kafka:29092)
set -euo pipefail

BOOTSTRAP="${BOOTSTRAP:-kafka:29092}"
KT=/opt/kafka/bin/kafka-topics.sh
DAY=86400000

create() {
  local name="$1" retention_ms="$2"
  "$KT" --bootstrap-server "$BOOTSTRAP" --create --if-not-exists \
    --topic "$name" --partitions 1 --replication-factor 1 \
    --config "retention.ms=$retention_ms"
}

create flows.raw        $((1 * DAY))
create flows.scored     $((1 * DAY))
create labels.requests  $((7 * DAY))
create labels.delayed   $((7 * DAY))
create drift.events     $((30 * DAY))
create control.commands $((30 * DAY))
create model.updates    $((30 * DAY))
create sim.clock        $((1 * DAY))

"$KT" --bootstrap-server "$BOOTSTRAP" --list
