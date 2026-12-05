-- Incluido por configure-etl.sql dentro de su transacción y base de destino.
-- Una concesión a PUBLIC no se puede contrarrestar revocando solo al ETL.
DO $$
BEGIN
  IF EXISTS (
    SELECT FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL aclexplode(c.relacl) acl
    WHERE n.nspname = 'public' AND acl.grantee = 0
    UNION ALL
    SELECT FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL aclexplode(a.attacl) acl
    WHERE n.nspname = 'public' AND acl.grantee = 0
  ) THEN
    RAISE EXCEPTION 'Unexpected PUBLIC data privileges; review grants before enabling ETL';
  END IF;
END;
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM :"etl";
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM :"etl";
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM :"etl";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
    REVOKE ALL ON TABLES FROM :"etl";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM :"etl";

-- Revocar a nivel tabla no elimina concesiones previas a nivel columna.
SELECT format('REVOKE ALL (%s) ON TABLE %I.%I FROM %I',
    string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum),
    n.nspname, c.relname, :'etl')
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
GROUP BY n.nspname, c.relname
\gexec
