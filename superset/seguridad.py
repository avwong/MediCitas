"""Roles por clinica, cuentas de prueba y seguridad por filas (RLS) en Superset (E2-10, CA7).

Se ejecuta dentro de la inicializacion de Superset (superset/docker-init.sh),
despues de importar el dashboard, y es repetible: cada ejecucion deja los roles,
las cuentas y las reglas exactamente como aqui se declaran.

Diseno
------
* Un rol por clinica (`clinica_demo`, `clinica_norte`, `clinica_sur`). Es un rol
  de SOLO LECTURA del dashboard: lista blanca de permisos, sin SQL Lab, sin
  edicion de datasets, conexiones ni reglas RLS, sin crear graficos ni dashboards.
* Cada rol tiene acceso unicamente a los datasets expuestos (`indicadores_citas`
  y `ctl_estado_dw`). Las tablas base del warehouse (fact_cita, dim_*) no estan
  registradas como datasets y la conexion no se expone en SQL Lab.
* Una regla RLS por clinica sobre `indicadores_citas`: Superset agrega
  `clinic_id = '<id>'` a TODA consulta de ese rol (graficos, exploracion de datos,
  respuestas cacheadas: la clave de cache incluye la regla), sin importar los
  filtros o parametros que envie el cliente.
* `ctl_estado_dw` no lleva regla RLS porque no contiene datos de clinicas: solo
  el estado del warehouse y el ultimo lote cargado.
* La cuenta administradora (reservada al evaluador) la crea docker-init.sh y no
  pertenece a ninguno de estos roles.

Las contrasenas llegan por entorno (SUPERSET_CLINICA_<SLUG>_PASSWORD).
"""

import os
import sys

from superset.app import create_app

# Las mismas clinicas de la semilla de la Etapa 1 y del conjunto de control.
CLINICAS = [
    {"slug": "demo", "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "nombre": "Clínica Demo"},
    {"slug": "norte", "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "nombre": "Clínica Norte"},
    {"slug": "sur", "id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "nombre": "Clínica Sur"},
]

DATASETS_EXPUESTOS = ["indicadores_citas", "ctl_estado_dw"]
DATASET_CON_CLINICA = "indicadores_citas"

# Lista blanca (permiso, vista) que necesita un rol para VER el dashboard.
PERMISOS_LECTURA = [
    ("can_read", "Dashboard"),
    ("can_read", "Chart"),
    ("can_read", "Dataset"),
    ("can_dashboard", "Superset"),
    ("can_dashboard_permalink", "Superset"),
    ("can_log", "Superset"),
    ("can_query", "Api"),
    ("can_query_form_data", "Api"),
    ("can_time_range", "Api"),
    ("can_read", "DashboardFilterStateRestApi"),
    ("can_write", "DashboardFilterStateRestApi"),
    ("can_read", "DashboardPermalinkRestApi"),
    ("can_write", "DashboardPermalinkRestApi"),
    ("can_read", "SecurityRestApi"),
    ("can_read", "AvailableDomains"),
    ("can_get", "MenuApi"),
    ("can_userinfo", "UserDBModelView"),
    ("can_recent_activity", "Log"),
    ("can_this_form_get", "ResetMyPasswordView"),
    ("can_this_form_post", "ResetMyPasswordView"),
    ("resetmypassword", "UserDBModelView"),
    ("menu_access", "Home"),
    ("menu_access", "Dashboards"),
]

# Permisos que ningun rol de clinica puede tener (se comprueba al terminar).
PERMISOS_PROHIBIDOS = [
    ("can_sql_json", "Superset"),
    ("can_execute_sql_query", "SQLLab"),
    ("can_read", "SQLLab"),
    ("can_write", "Dataset"),
    ("can_write", "Database"),
    ("can_write", "RowLevelSecurity"),
    ("can_write", "Chart"),
    ("can_write", "Dashboard"),
    ("can_read", "RowLevelSecurity"),
    ("can_read", "Database"),
    ("can_csv", "Superset"),
    ("can_explore", "Superset"),
    ("can_explore_json", "Superset"),
    ("menu_access", "SQL Lab"),
    ("menu_access", "Databases"),
    ("menu_access", "Datasets"),
]


def entorno(nombre):
    valor = os.environ.get(nombre)
    if not valor:
        sys.exit(f"[seguridad] falta la variable de entorno {nombre}")
    return valor


def main():
    app = create_app()
    with app.app_context():
        from superset import db
        from superset.connectors.sqla.models import RowLevelSecurityFilter, SqlaTable
        from superset.utils.core import RowLevelSecurityFilterType

        sm = app.appbuilder.sm

        datasets = {}
        for nombre in DATASETS_EXPUESTOS:
            ds = db.session.query(SqlaTable).filter_by(table_name=nombre).one_or_none()
            if ds is None:
                sys.exit(f"[seguridad] el dataset {nombre} no existe: ¿se importo el dashboard?")
            datasets[nombre] = ds

        # Solo los datasets expuestos deben existir: ninguna tabla base como dataset.
        extras = {d.table_name for d in db.session.query(SqlaTable).all()} - set(DATASETS_EXPUESTOS)
        if extras:
            sys.exit(f"[seguridad] hay datasets no autorizados registrados: {sorted(extras)}")

        pvm_lectura = []
        for permiso, vista in PERMISOS_LECTURA:
            pvm = sm.find_permission_view_menu(permiso, vista)
            if pvm is None:
                print(f"[seguridad] aviso: no existe el permiso {permiso} en {vista}; se omite")
                continue
            pvm_lectura.append(pvm)
        pvm_datasets = []
        for ds in datasets.values():
            pvm = sm.find_permission_view_menu("datasource_access", ds.get_perm())
            if pvm is None:
                sys.exit(f"[seguridad] falta datasource_access de {ds.table_name}")
            pvm_datasets.append(pvm)

        for c in CLINICAS:
            rol_nombre = f"clinica_{c['slug']}"
            rol = sm.find_role(rol_nombre) or sm.add_role(rol_nombre)
            rol.permissions = pvm_lectura + pvm_datasets
            db.session.commit()

            # Comprobacion: ningun permiso prohibido.
            tiene = {(p.permission.name, p.view_menu.name) for p in rol.permissions}
            indebidos = sorted(tiene & set(PERMISOS_PROHIBIDOS))
            if indebidos:
                sys.exit(f"[seguridad] el rol {rol_nombre} tiene permisos prohibidos: {indebidos}")

            # Regla RLS: toda consulta del rol sobre el dataset lleva el filtro de su clinica.
            nombre_regla = f"rls_{rol_nombre}"
            regla = db.session.query(RowLevelSecurityFilter).filter_by(name=nombre_regla).one_or_none()
            if regla is None:
                regla = RowLevelSecurityFilter(name=nombre_regla)
                db.session.add(regla)
            regla.description = f"Solo las filas de {c['nombre']}"
            regla.filter_type = RowLevelSecurityFilterType.REGULAR
            regla.group_key = None
            regla.clause = f"clinic_id = '{c['id']}'"
            regla.roles = [rol]
            regla.tables = [datasets[DATASET_CON_CLINICA]]
            db.session.commit()

            # Cuenta local de prueba, solo con su rol.
            usuario = f"clinica.{c['slug']}"
            clave = entorno(f"SUPERSET_CLINICA_{c['slug'].upper()}_PASSWORD")
            existente = sm.find_user(username=usuario)
            if existente is None:
                sm.add_user(usuario, "Administrador", c["nombre"], f"{usuario}@medicitas.local", rol, password=clave)
            else:
                existente.roles = [rol]
                existente.active = True
                db.session.commit()
                sm.reset_password(existente.id, clave)
            print(f"[seguridad] {usuario}: rol {rol_nombre}, RLS {regla.clause}")

        print("[seguridad] listo")


if __name__ == "__main__":
    main()
