-- 由 DBA 在目标 PostgreSQL 实例的 revmoment_ai 库中运行。
-- 全程只读。不需要密码、连接选项或业务行内容。账号缺失时权限列为空。
BEGIN READ ONLY;

SELECT current_database() AS connected_database,
       current_user AS connected_user,
       current_setting('server_version') AS server_version,
       inet_server_addr() AS server_address, inet_server_port() AS server_port,
       pg_postmaster_start_time() AS instance_started_at,
       to_regrole('semantic_audit') AS archive_role,
       pg_is_in_recovery() AS is_replica;

SELECT d.datname, d.oid AS database_oid, d.datallowconn, r.oid IS NOT NULL AS role_present, r.rolcanlogin,
       CASE WHEN r.oid IS NOT NULL THEN r.rolvaliduntil IS NULL OR r.rolvaliduntil > now() END AS not_expired,
       has_database_privilege(r.oid, d.oid, 'CONNECT') AS can_connect,
       r.rolsuper, r.oid = d.datdba AS db_owner
FROM (VALUES ('revmoment_ai', 'semantic_audit')) AS target(db_name, role_name)
LEFT JOIN pg_catalog.pg_database d ON d.datname = target.db_name
LEFT JOIN pg_catalog.pg_roles r ON r.rolname = target.role_name;

WITH expected(ns, tbl) AS (VALUES
    ('decision','decision_run'), ('decision','decision_evidence'),
    ('decision','decision_judgment'), ('decision','decision_candidate'),
    ('decision','decision_result'), ('audit','mcp_call_log'), ('audit','rejected_write')
)
SELECT e.ns, e.tbl, n.oid IS NOT NULL AS schema_present, c.oid IS NOT NULL AS table_present,
       has_schema_privilege(r.oid, n.oid, 'USAGE') AS schema_usage,
       has_table_privilege(r.oid, c.oid, 'SELECT') AS can_read,
       has_table_privilege(r.oid, c.oid, 'INSERT') AS can_insert,
       has_table_privilege(r.oid, c.oid, 'DELETE') AS can_delete,
       has_table_privilege(r.oid, c.oid, 'TRUNCATE') AS can_truncate,
       CASE WHEN e.tbl <> 'rejected_write' THEN EXISTS (
           SELECT 1 FROM pg_catalog.pg_trigger t
           WHERE t.tgrelid = c.oid AND t.tgname = 'guard_archive' AND t.tgenabled IN ('O','A')
       ) END AS guard_enabled
FROM expected e
LEFT JOIN pg_catalog.pg_roles r ON r.rolname = 'semantic_audit'
LEFT JOIN pg_catalog.pg_namespace n ON n.nspname = e.ns
LEFT JOIN pg_catalog.pg_class c ON c.relnamespace = n.oid AND c.relname = e.tbl AND c.relkind IN ('r','p')
ORDER BY e.ns, e.tbl;

WITH updates(ns, tbl, col) AS (
    SELECT 'decision', 'decision_run', unnest(ARRAY['status','closed_at','manifest','manifest_hash','close_reason'])
    UNION ALL
    SELECT 'audit', 'mcp_call_log', unnest(ARRAY['status','ended_at','elapsed_ms','error_code','snapshot',
        'visible','snapshot_hash','visible_hash','fields','finish_hash','versions'])
)
SELECT u.ns, u.tbl, u.col, a.attnum IS NOT NULL AS column_present,
       has_column_privilege(r.oid, c.oid, a.attnum, 'UPDATE') AS can_update
FROM updates u
LEFT JOIN pg_catalog.pg_roles r ON r.rolname = 'semantic_audit'
LEFT JOIN pg_catalog.pg_namespace n ON n.nspname = u.ns
LEFT JOIN pg_catalog.pg_class c ON c.relnamespace = n.oid AND c.relname = u.tbl
LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attname = u.col AND NOT a.attisdropped
ORDER BY u.ns, u.tbl, u.col;
ROLLBACK;
