#!/usr/bin/env bash
# Run in GitHub Actions with its disposable PostgreSQL service.
set -euo pipefail
service_id=${1:?supply the disposable service container ID}
out_dir=${2:?supply an empty artifact directory}
mkdir "$out_dir"
# Use the server's own major version of pg_dump and pg_restore.
db() { docker exec -i "$service_id" "$@" ; }
db createdb -U postgres e7_drill_source
db createdb -U postgres e7_drill_restored
PGDATABASE=e7_drill_source python manage.py migrate --no-input
PGDATABASE=e7_drill_source python -m scripts.pilot_restore seed "$out_dir/reference.json"
db pg_dump -U postgres -Fc e7_drill_source > "$out_dir/pilot.dump"
db pg_restore --exit-on-error --single-transaction -U postgres -d e7_drill_restored < "$out_dir/pilot.dump"
PGDATABASE=e7_drill_restored python -m scripts.pilot_restore restore-check "$out_dir/reference.json" | tee "$out_dir/result.txt"
sha256sum "$out_dir/pilot.dump" >> "$out_dir/result.txt"
