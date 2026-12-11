-- Первичное развёртывание ролей и баз. Запускается один раз из provision.sh.
\set ON_ERROR_STOP on

CREATE ROLE migration_owner LOGIN PASSWORD :'migration_password';
CREATE ROLE filter_api LOGIN PASSWORD :'filter_api_password';
CREATE ROLE filter_worker LOGIN PASSWORD :'filter_worker_password';
CREATE ROLE filter_operator LOGIN PASSWORD :'filter_operator_password';
CREATE ROLE registry_service LOGIN PASSWORD :'registry_service_password';

CREATE DATABASE filter_db OWNER migration_owner ENCODING 'UTF8' TEMPLATE template0;
CREATE DATABASE registry_db OWNER migration_owner ENCODING 'UTF8' TEMPLATE template0;

REVOKE ALL ON DATABASE filter_db FROM PUBLIC;
GRANT CONNECT ON DATABASE filter_db TO filter_api, filter_worker, filter_operator;

REVOKE ALL ON DATABASE registry_db FROM PUBLIC;
GRANT CONNECT ON DATABASE registry_db TO registry_service;

\connect filter_db
ALTER SCHEMA public OWNER TO migration_owner;

\connect registry_db
ALTER SCHEMA public OWNER TO migration_owner;
