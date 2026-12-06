"""Prueba del experimento de optimización (E2-12) con un volumen pequeño.

No mide tiempos (en una prueba no son estables): comprueba que el
experimento se reproduce, que las dos variantes devuelven el mismo resultado,
que el plan de la variante particionada poda particiones y que deja el informe
con las corridas crudas.
"""

import json

from medicitas_etl import optimizacion


def test_experimento_de_particiones(spark_dw):
    codigo, carpeta = optimizacion.main(["--origen", "sintetico", "--filas", "30000", "--repeticiones", "3"])
    assert codigo == 0
    informe = json.loads((carpeta / "informe.json").read_text(encoding="utf-8"))
    assert informe["resultados_iguales"] is True
    assert informe["filas"] == 30000 and informe["meses"] == 36
    a, b = informe["resumen"]["A_sin_particion"], informe["resumen"]["B_particionada"]
    assert a["corridas"] == b["corridas"] == 3
    assert len(informe["corridas"]["A_sin_particion"]) == 4  # en frío + 3
    assert b["archivos_leidos"] < a["archivos_leidos"]
    assert b["bytes_leidos"] < a["bytes_leidos"]
    assert any("PartitionFilters: [isnotnull(mes_atencion" in l for l in informe["plan"]["B_particionada"])
    assert all("PartitionFilters: []" in l for l in informe["plan"]["A_sin_particion"] if "FileScan" in l)
    assert (carpeta / "informe.md").exists()
    assert not (carpeta / "datos").exists()


def test_misma_semilla_mismos_datos(spark_dw):
    uno = optimizacion.generar(spark_dw, 2000, 7).drop("cargado_en").collect()
    dos = optimizacion.generar(spark_dw, 2000, 7).drop("cargado_en").collect()
    otra = optimizacion.generar(spark_dw, 2000, 8).drop("cargado_en").collect()
    assert uno == dos
    assert uno != otra
