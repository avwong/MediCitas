"""La exportación de Superset versionada debe ser exactamente lo que genera el generador.

No necesita la pila levantada. Si falla, ejecute `python superset/generar_exportacion.py`
y revise el cambio: las consultas de superset/consultas/ alimentan el dataset del dashboard.
"""

import filecmp
import importlib.util
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def _generador():
    spec = importlib.util.spec_from_file_location("generar_exportacion", RAIZ / "superset" / "generar_exportacion.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_la_exportacion_versionada_coincide_con_el_generador(tmp_path):
    destino = tmp_path / "exportacion"
    _generador().main(destino)
    versionada = RAIZ / "superset" / "exportacion"
    cmp = filecmp.dircmp(destino, versionada)
    diferencias = []

    def recorrer(c, prefijo=""):
        diferencias.extend(prefijo + n for n in c.left_only + c.right_only + c.diff_files)
        for nombre, sub in c.subdirs.items():
            recorrer(sub, f"{prefijo}{nombre}/")

    recorrer(cmp)
    assert not diferencias, f"exportación desactualizada: {diferencias}"


def test_el_dataset_usa_el_sql_de_las_cuatro_consultas():
    texto = (RAIZ / "superset" / "exportacion" / "datasets" / "MediCitas_DW" / "indicadores_citas.yaml").read_text(encoding="utf-8")
    for fragmento in ["count_if(estado = 'no_show')", "NULLIF(denominador, 0)", "count_if(estado <> 'rescheduled')", "GROUPING SETS"]:
        assert fragmento in texto
