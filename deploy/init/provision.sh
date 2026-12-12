#!/bin/sh
# Идемпотентное развёртывание ролей и баз: повторный запуск допустим.
set -eu

exists=$(psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = 'migration_owner'")
if [ "$exists" = "1" ]; then
  echo "provision: роли уже созданы, пропуск"
else

psql -v ON_ERROR_STOP=1 --dbname postgres \
  -v migration_password="${MIGRATION_OWNER_PASSWORD:?}" \
  -v filter_api_password="${FILTER_API_PASSWORD:?}" \
  -v filter_worker_password="${FILTER_WORKER_PASSWORD:?}" \
  -v filter_operator_password="${FILTER_OPERATOR_PASSWORD:?}" \
  -v registry_service_password="${REGISTRY_SERVICE_PASSWORD:?}" \
  -f /init/provision.sql
fi

psql -v ON_ERROR_STOP=1 --dbname filter_db -c 'CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public'

echo "provision: готово"
