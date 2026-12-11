-- Выполняет администратор кластера в выделенном новом экземпляре через psql.
\set ON_ERROR_STOP on
CREATE ROLE migration_owner NOLOGIN;
CREATE ROLE filter_api LOGIN;
CREATE ROLE filter_worker LOGIN;
CREATE ROLE filter_operator LOGIN;
CREATE ROLE registry_service LOGIN;
CREATE DATABASE filter_db OWNER migration_owner;
CREATE DATABASE registry_db OWNER migration_owner;
REVOKE ALL ON DATABASE filter_db, registry_db FROM PUBLIC;
GRANT CONNECT ON DATABASE filter_db TO filter_api, filter_worker, filter_operator;
GRANT CONNECT ON DATABASE registry_db TO registry_service;
ALTER ROLE filter_api SET statement_timeout = '3s';
ALTER ROLE filter_worker SET statement_timeout = '3s';
ALTER ROLE registry_service SET statement_timeout = '3s';
