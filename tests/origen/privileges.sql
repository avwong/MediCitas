DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname IN ('agenda_etl','tenancy_etl')
        AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit)) THEN
        RAISE EXCEPTION 'ETL role attributes exceed least privilege';
    END IF;
    IF EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r ON r.oid IN (m.member,m.roleid)
        WHERE r.rolname IN ('agenda_etl','tenancy_etl')) THEN
        RAISE EXCEPTION 'ETL role has memberships';
    END IF;
    IF (SELECT count(*) FROM pg_policies WHERE schemaname='public' AND policyname='etl_read'
        AND cmd='SELECT' AND roles=ARRAY['agenda_etl']::name[] AND qual='true') <> 5 THEN
        RAISE EXCEPTION 'Expected five SELECT-only ETL policies';
    END IF;
    IF EXISTS (SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r' AND
          (has_table_privilege('agenda_etl',c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN'))) THEN
        RAISE EXCEPTION 'ETL has a table-level grant instead of column grants';
    END IF;
    IF EXISTS (SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prosecdef AND has_function_privilege('agenda_etl',p.oid,'EXECUTE')
          AND p.oid <> 'public.etl_lock_source()'::regprocedure) THEN
        RAISE EXCEPTION 'ETL can execute a SECURITY DEFINER function other than the fixed source lock';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_proc WHERE oid='public.etl_lock_source()'::regprocedure
        AND prosecdef AND pronargs=0 AND prorettype='void'::regtype
        AND proowner='agenda_owner'::regrole
        AND proconfig=ARRAY['search_path=pg_catalog, pg_temp'])
       OR has_function_privilege('agenda_app','public.etl_lock_source()','EXECUTE') THEN
        RAISE EXCEPTION 'Invalid privileges or configuration of source lock';
    END IF;
    RAISE NOTICE 'ok - atributos ETL, membresías, ACL y cinco políticas SELECT';
END;
$$;
