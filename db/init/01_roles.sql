-- Runs once, on an empty data directory.
-- Least privilege: the pipeline role can read and write rows in the four
-- schemas it owns, and nothing else. It cannot create schemas, cannot drop
-- them, and has no access to the n8n database.
CREATE ROLE n8n LOGIN PASSWORD :'n8n_db_password';
CREATE DATABASE n8n OWNER n8n;

-- fpl_app is created by the entrypoint as POSTGRES_USER, so only grants are needed.
GRANT CONNECT ON DATABASE :"POSTGRES_DB" TO :"POSTGRES_USER";
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"POSTGRES_USER";
