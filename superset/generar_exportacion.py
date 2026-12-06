"""Genera superset/exportacion/: conexion, datasets, graficos y dashboard de MediCitas.

Es la unica fuente de esas exportaciones. Las consultas de los datasets salen
de superset/consultas/*.sql, asi el dashboard y las pruebas usan exactamente el
mismo SQL. Los UUID son fijos (derivados del nombre) para que reimportar
actualice los objetos en lugar de duplicarlos.

    python superset/generar_exportacion.py
"""

import json
import re
import shutil
import uuid
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent
CONSULTAS = RAIZ / "consultas"
SALIDA = RAIZ / "exportacion"
BASE = "medicitas_dw"
TTL = 60  # segundos de cache de los indicadores (coincide con SUPERSET_CACHE_TTL)


def uid(nombre: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"medicitas/superset/{nombre}"))


def guardar(ruta: Path, contenido: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        yaml.safe_dump(contenido, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8", newline="\n"
    )


def cuerpo_de(archivo: str) -> str:
    """Lee una consulta sin comentarios `--`, sin `;` final y sin su ORDER BY."""
    lineas = [l for l in (CONSULTAS / archivo).read_text(encoding="utf-8").splitlines() if not l.strip().startswith("--")]
    texto = "\n".join(lineas).strip().rstrip(";")
    # ORDER BY final: dentro de una subconsulta no aporta y Superset ordena por su cuenta.
    return re.sub(r"\nORDER BY [^\n]*$", "", texto)


CLAVE = ["nivel", "clinic_id", "mes_atencion", "practitioner_id", "service_id"]


def sql_unificado() -> str:
    """Une las cuatro consultas en un solo dataset.

    Los filtros nativos de Superset solo aplican a graficos del mismo dataset;
    con un dataset por indicador, filtrar por clinica o mes dejaria sin filtrar
    a tres de los cuatro graficos. Se une por la clave del grupo con igualdad
    que tolera NULL (<=>), porque practitioner_id y service_id son NULL en
    los niveles donde no aplican.
    """
    a, b, c, d = (cuerpo_de(f) for f in ["01_citas_por_estado.sql", "02_ausentismo.sql", "03_cancelacion.sql", "04_anticipacion.sql"])

    def union(alias):
        return " AND ".join(f"a.{k} <=> {alias}.{k}" for k in CLAVE)

    return (
        "SELECT\n"
        "    a.nivel, a.clinic_id, a.clinica, a.mes_atencion, a.practitioner_id, a.profesional, a.service_id, a.servicio,\n"
        "    COALESCE(a.profesional, a.servicio, a.clinica) AS segmento,\n"
        "    a.booked, a.attended, a.no_show, a.cancelled, a.rescheduled, a.total,\n"
        "    b.ausentes, b.denominador AS denominador_ausentismo, b.ausentismo,\n"
        "    c.canceladas, c.denominador AS denominador_cancelacion, c.cancelacion,\n"
        "    d.horas_total, d.citas_base, d.anticipacion_promedio_horas\n"
        f"FROM (\n{a}\n) a\n"
        f"JOIN (\n{b}\n) b ON {union('b')}\n"
        f"JOIN (\n{c}\n) c ON {union('c')}\n"
        f"JOIN (\n{d}\n) d ON {union('d')}"
    )


def columna(nombre, tipo, etiqueta=None, dttm=False, descripcion=None):
    return {
        "column_name": nombre, "verbose_name": etiqueta, "is_dttm": dttm, "is_active": True, "type": tipo,
        "advanced_data_type": None, "groupby": True, "filterable": True, "expression": None,
        "description": descripcion, "python_date_format": None, "extra": {},
    }


def metrica(nombre, etiqueta, expresion, formato=None, descripcion=None):
    return {
        "metric_name": nombre, "verbose_name": etiqueta, "metric_type": None, "expression": expresion,
        "description": descripcion, "d3format": formato, "currency": None, "extra": {}, "warning_text": None,
    }


COLUMNAS_COMUNES = [
    columna("nivel", "VARCHAR", "Desglose", descripcion="clinica, profesional o servicio"),
    columna("clinic_id", "VARCHAR", "Id de clínica"),
    columna("clinica", "VARCHAR", "Clínica"),
    columna("mes_atencion", "VARCHAR", "Mes de atención"),
    columna("practitioner_id", "VARCHAR", "Id de profesional"),
    columna("profesional", "VARCHAR", "Profesional"),
    columna("service_id", "VARCHAR", "Id de servicio"),
    columna("servicio", "VARCHAR", "Servicio"),
    columna("segmento", "VARCHAR", "Segmento", descripcion="Profesional, servicio o clínica según el desglose"),
]


def dataset():
    columnas = COLUMNAS_COMUNES + [
        columna(c, "BIGINT") for c in ["booked", "attended", "no_show", "cancelled", "rescheduled", "total", "ausentes",
                                       "denominador_ausentismo", "canceladas", "denominador_cancelacion", "citas_base"]
    ] + [columna(c, "DOUBLE") for c in ["ausentismo", "cancelacion", "horas_total", "anticipacion_promedio_horas"]]
    metricas = [metrica(f"sum_{c}", etiqueta, f"SUM({c})") for c, etiqueta in [
        ("booked", "Reservadas"), ("attended", "Atendidas"), ("no_show", "Ausentes"),
        ("cancelled", "Canceladas"), ("rescheduled", "Reprogramadas")]] + [
        metrica("tasa_ausentismo", "Tasa de ausentismo", "SUM(ausentes) / NULLIF(SUM(denominador_ausentismo), 0)", ".1%",
                "ausentes / (atendidas + ausentes). Sin datos si el denominador es 0."),
        metrica("tasa_cancelacion", "Tasa de cancelación", "SUM(canceladas) / NULLIF(SUM(denominador_cancelacion), 0)", ".1%",
                "canceladas / (reservadas + atendidas + ausentes + canceladas). No cuenta reprogramadas."),
        metrica("anticipacion_horas", "Anticipación promedio (horas)", "SUM(horas_total) / NULLIF(SUM(citas_base), 0)", ".1f",
                "Promedio de horas entre creación y atención programada, sin reprogramadas."),
    ]
    return {
        "table_name": "indicadores_citas", "main_dttm_col": None,
        "description": "Los cuatro indicadores (superset/consultas/) unidos por clínica, mes y desglose",
        "default_endpoint": None, "offset": 0, "cache_timeout": TTL, "catalog": None, "schema": BASE, "sql": sql_unificado(),
        "params": None, "template_params": None, "filter_select_enabled": True, "fetch_values_predicate": None, "extra": {},
        "normalize_columns": False, "always_filter_main_dttm": False, "uuid": uid("dataset/indicadores_citas"),
        "metrics": metricas, "columns": columnas, "version": "1.0.0", "database_uuid": uid("database"),
    }


DATASETS = {"indicadores_citas": dataset()}

ULTIMA_CARGA = {
    "table_name": "ctl_estado_dw", "main_dttm_col": None, "description": "Estado del warehouse y última carga completada",
    "default_endpoint": None, "offset": 0, "cache_timeout": -1, "catalog": None, "schema": BASE, "sql": None,
    "params": None, "template_params": None, "filter_select_enabled": False, "fetch_values_predicate": None,
    "extra": {}, "normalize_columns": False, "always_filter_main_dttm": False, "uuid": uid("dataset/ctl_estado_dw"),
    "metrics": [metrica("count", "COUNT(*)", "COUNT(*)")],
    "columns": [
        columna("estado", "VARCHAR", "Estado"),
        columna("ultimo_lote_id", "VARCHAR", "Último lote completado"),
        columna("ultima_carga_terminada_en", "TIMESTAMP", "Última carga terminada (UTC)", dttm=True),
        columna("actualizado_en", "TIMESTAMP", "Actualizado en (UTC)", dttm=True),
    ],
    "version": "1.0.0", "database_uuid": uid("database"),
}

BASE_CHART = {
    "x_axis": "mes_atencion", "xAxisForceCategorical": True, "x_axis_sort_asc": True, "row_limit": 1000,
    "show_legend": True, "legendType": "scroll", "legendOrientation": "top", "orientation": "vertical",
    "y_axis_format": ".1%", "tooltipTimeFormat": "smart_date", "rich_tooltip": True, "show_value": False,
    "truncateYAxis": False, "y_axis_title_margin": 30, "y_axis_title_position": "Left",
    "extra_form_data": {}, "adhoc_filters": [], "annotation_layers": [], "forecastEnabled": False,
    "time_grain_sqla": None, "granularity_sqla": None,
}


def grafico(nombre, titulo, descripcion, dataset_nombre, viz, extras, cache=TTL):
    params = {**BASE_CHART, "viz_type": viz, **extras}
    return {
        "slice_name": titulo, "description": descripcion, "certified_by": None, "certification_details": None,
        "viz_type": viz, "params": params, "query_context": None, "cache_timeout": cache,
        "uuid": uid(f"chart/{nombre}"), "version": "1.0.0",
        "dataset_uuid": DATASETS[dataset_nombre]["uuid"] if dataset_nombre in DATASETS else ULTIMA_CARGA["uuid"],
    }


def razon(metrica_nombre, etiqueta_y, formato):
    return {
        "metrics": [metrica_nombre], "groupby": ["segmento"], "y_axis_format": formato,
        "y_axis_title": etiqueta_y, "x_axis_title": "Mes de atención", "x_axis_title_margin": 15,
        "stack": False, "order_desc": False,
    }


CHARTS = {
    "citas_por_estado": grafico(
        "citas_por_estado", "Citas por estado",
        "Cantidad de citas por estado y mes de atención programada. Reprogramada es un estado independiente de cancelada.",
        "indicadores_citas", "echarts_timeseries_bar",
        {"metrics": ["sum_booked", "sum_attended", "sum_no_show", "sum_cancelled", "sum_rescheduled"], "groupby": [],
         "y_axis_format": ",d", "y_axis_title": "Citas", "x_axis_title": "Mes de atención", "x_axis_title_margin": 15,
         "stack": True, "order_desc": False}),
    "tasa_ausentismo": grafico(
        "tasa_ausentismo", "Tasa de ausentismo",
        "Ausentes / (atendidas + ausentes). Un mes sin atendidas ni ausentes aparece sin dato, no en cero.",
        "indicadores_citas", "echarts_timeseries_bar", razon("tasa_ausentismo", "Ausentismo (%)", ".1%")),
    "tasa_cancelacion": grafico(
        "tasa_cancelacion", "Tasa de cancelación",
        "Canceladas / (reservadas + atendidas + ausentes + canceladas). Las reprogramadas no cuentan. Sin dato si el denominador es 0.",
        "indicadores_citas", "echarts_timeseries_bar", razon("tasa_cancelacion", "Cancelación (%)", ".1%")),
    "anticipacion": grafico(
        "anticipacion", "Anticipación promedio de las reservas",
        "Horas promedio entre la creación y la atención programada, sin contar reprogramadas.",
        "indicadores_citas", "echarts_timeseries_bar", razon("anticipacion_horas", "Horas", ",.1f")),
    "ultima_carga": grafico(
        "ultima_carga", "Última carga completada",
        "Estado del warehouse y último lote cargado. Este grafico nunca se guarda en cache.",
        "ctl_estado_dw", "table",
        {"query_mode": "raw", "all_columns": ["estado", "ultimo_lote_id", "ultima_carga_terminada_en"],
         "metrics": [], "groupby": [], "order_desc": True, "row_limit": 1, "include_search": False,
         "page_length": 0, "show_cell_bars": False, "table_timestamp_format": "%Y-%m-%d %H:%M:%S UTC",
         "extra_form_data": {}, "adhoc_filters": [], "order_by_cols": [],
         "column_config": {"estado": {"horizontalAlign": "left"}}},
        cache=-1),
}
CHARTS["ultima_carga"]["dataset_uuid"] = ULTIMA_CARGA["uuid"]


def filtro(nombre, etiqueta, columna_nombre, dataset_nombre, defecto=None, obligatorio=False, multiple=True):
    return {
        "id": f"NATIVE_FILTER-{uid('filtro/' + nombre)[:12]}", "controlValues": {
            "enableEmptyFilter": obligatorio, "defaultToFirstItem": False, "multiSelect": multiple,
            "searchAllOptions": False, "inverseSelection": False},
        "name": etiqueta, "filterType": "filter_select", "targets": [
            {"column": {"name": columna_nombre}, "datasetUuid": DATASETS[dataset_nombre]["uuid"]}],
        "defaultDataMask": {
            "extraFormData": {"filters": [{"col": columna_nombre, "op": "IN", "val": defecto}]} if defecto else {},
            "filterState": {"value": defecto} if defecto else {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "type": "NATIVE_FILTER",
        "description": "",
    }


def dashboard():
    orden = [
        ["ultima_carga"],
        ["citas_por_estado", "anticipacion"],
        ["tasa_ausentismo", "tasa_cancelacion"],
    ]
    posicion = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
        "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [f"ROW-{i}" for i in range(len(orden))], "parents": ["ROOT_ID"]},
        "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": "MediCitas · Indicadores de citas"}},
    }
    n = 0
    for i, fila in enumerate(orden):
        hijos = []
        for nombre in fila:
            n += 1
            ident = f"CHART-{nombre}"
            hijos.append(ident)
            ancho = 12 if len(fila) == 1 else 6
            posicion[ident] = {
                "type": "CHART", "id": ident, "children": [], "parents": ["ROOT_ID", "GRID_ID", f"ROW-{i}"],
                "meta": {"chartId": n, "width": ancho, "height": 18 if nombre == "ultima_carga" else 50,
                         "sliceName": CHARTS[nombre]["slice_name"], "uuid": CHARTS[nombre]["uuid"]}}
        posicion[f"ROW-{i}"] = {"type": "ROW", "id": f"ROW-{i}", "children": hijos, "parents": ["ROOT_ID", "GRID_ID"],
                                "meta": {"background": "BACKGROUND_TRANSPARENT"}}
    filtros = [
        filtro("clinica", "Clínica", "clinica", "indicadores_citas", multiple=True),
        filtro("mes", "Mes de atención", "mes_atencion", "indicadores_citas", multiple=True),
        filtro("desglose", "Desglose", "nivel", "indicadores_citas", defecto=["clinica"], obligatorio=True, multiple=False),
    ]
    metadata = {
        "timed_refresh_immune_slices": [], "expanded_slices": {}, "refresh_frequency": TTL,
        "color_scheme": "", "label_colors": {}, "shared_label_colors": {}, "color_scheme_domain": [],
        "cross_filters_enabled": False, "native_filter_configuration": filtros, "chart_configuration": {},
        "global_chart_configuration": {"scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "chartsInScope": []},
        "default_filters": "{}",
    }
    return {
        "dashboard_title": "MediCitas · Indicadores de citas", "description": "Citas, ausentismo, cancelación y anticipación por clínica.",
        "css": "", "slug": "indicadores-citas", "certified_by": None, "certification_details": None,
        "published": True, "uuid": uid("dashboard"), "position": posicion, "metadata": metadata, "version": "1.0.0",
    }


def main(salida: Path = SALIDA) -> None:
    if salida.exists():
        shutil.rmtree(salida)
    guardar(salida / "metadata.yaml", {"version": "1.0.0", "type": "Dashboard", "timestamp": "2026-12-05T00:00:00+00:00"})
    guardar(salida / "databases" / "MediCitas_DW.yaml", {
        "database_name": "MediCitas DW", "sqlalchemy_uri": f"hive://hive@spark-thrift:10000/{BASE}",
        "cache_timeout": None, "expose_in_sqllab": False, "allow_run_async": False, "allow_ctas": False,
        "allow_cvas": False, "allow_dml": False, "allow_file_upload": False, "extra": {
            "allows_virtual_table_explore": True, "engine_params": {"connect_args": {"auth": "NONE"}}},
        "uuid": uid("database"), "version": "1.0.0"})
    for d in list(DATASETS.values()) + [ULTIMA_CARGA]:
        guardar(salida / "datasets" / "MediCitas_DW" / f"{d['table_name']}.yaml", d)
    for nombre, c in CHARTS.items():
        guardar(salida / "charts" / f"{nombre}.yaml", c)
    guardar(salida / "dashboards" / "indicadores-citas.yaml", dashboard())
    print(f"exportacion generada en {salida}")


if __name__ == "__main__":
    main()
