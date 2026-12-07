"""Prueba del SCD2 de profesional contra el pipeline completo (OLTP -> DAG -> warehouse).

Recorre lo que el enunciado pide para el módulo de SCD tipo 2: citas anteriores
y posteriores a un cambio de especialidad, y que cada hecho conserve la versión
del profesional que correspondía a su instante de negocio (`creada_en`).

Usa la pila real, no datos de prueba en memoria:

  1. Inserta en el OLTP (agenda_db) un profesional sintético y una cita C1.
  2. Ejecuta el DAG `medicitas_olap` (extracción, transformación, validación, carga).
  3. Cambia la especialidad del profesional en el OLTP, crea una cita C2 y cancela C1.
  4. Ejecuta el DAG otra vez.
  5. Repite el cambio (mismo valor) y ejecuta el DAG por tercera vez.

Después de cada ejecución consulta el warehouse por Spark Thrift Server, como lo
haría Superset. Cada ejecución usa un profesional con identificadores nuevos, así
que la prueba se puede repetir sobre la misma pila.

Requisitos: pila levantada con COMPOSE_FILE=docker-compose.olap.yml, variables de
`.env` en el entorno (AGENDA_DB_OWNER_PASSWORD) y el DAG sin ejecuciones en curso.

    docker compose up -d --build spark-thrift airflow-api airflow-scheduler airflow-dag-processor
    python -m pytest tests/scd2_etl -v -p no:cacheprovider
"""

import json
import os
import random
import subprocess
import time
import uuid
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
CLINICA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"  # Clínica Demo
ESPECIALIDAD_A = "e1e1e1e1-0000-4000-8000-000000000001"  # Medicina general
ESPECIALIDAD_B = "e1e1e1e1-0000-4000-8000-000000000003"  # Cardiología
SERVICIO = "d1d1d1d1-0000-4000-8000-000000000001"  # Consulta general (30 min)
PACIENTE_A = "13fec35e-3dcc-4061-a39f-fd3470660859"
PACIENTE_B = "98dd6a00-4cc3-4cfa-a9e3-4dceab923993"
ESPERA_DAG_SEGUNDOS = 1200

CLAVE_OWNER = os.environ.get("AGENDA_DB_OWNER_PASSWORD")
pytestmark = pytest.mark.skipif(not CLAVE_OWNER, reason="falta AGENDA_DB_OWNER_PASSWORD en el entorno")


def _ejecutar(*args, entrada=None, tiempo=600):
    # Sin entrada explícita, stdin vacío: beeline se queda esperando si hereda una terminal.
    resultado = subprocess.run(
        args, cwd=RAIZ, input=entrada, stdin=None if entrada is not None else subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", timeout=tiempo,
    )
    if resultado.returncode != 0:
        # Solo se muestran los primeros argumentos: más adelante puede ir una contraseña.
        raise AssertionError(f"{' '.join(args[:2])} falló ({resultado.returncode}):\n{resultado.stderr[-1500:]}")
    return resultado.stdout


def oltp(sql):
    """Ejecuta SQL en agenda_db como propietario y devuelve las filas separadas por '|'."""
    salida = _ejecutar(
        "docker", "exec", "-i", "-e", f"PGPASSWORD={CLAVE_OWNER}", "medicitas-postgres",
        "psql", "-U", "agenda_owner", "-d", "agenda_db", "-v", "ON_ERROR_STOP=1", "-At", "-F", "|",
        entrada=sql,
    )
    return [linea.split("|") for linea in salida.splitlines() if linea.strip() and not linea.startswith(("INSERT", "UPDATE", "SET"))]


def warehouse(sql):
    """Consulta medicitas_dw por Spark Thrift Server (como Superset) y devuelve filas."""
    salida = _ejecutar(
        "docker", "compose", "exec", "-T", "spark-thrift", "/opt/spark/bin/beeline",
        "-u", "jdbc:hive2://localhost:10000/medicitas_dw", "--silent=true", "--outputformat=tsv2", "-e", sql,
    )
    # beeline imprime la cabecera pegada al prompt ("0: jdbc:...> col1\tcol2"): se quita el prompt
    # y se conserva la línea, que es la cabecera; las demás son las filas.
    lineas = [l.split("> ", 1)[1] if l.startswith("0: jdbc") else l for l in salida.splitlines()]
    lineas = [l for l in lineas if l.strip() and "WARN" not in l]
    assert lineas, f"beeline no devolvió cabecera para: {sql}"
    return [l.split("\t") for l in lineas[1:]]


def ejecutar_dag(sufijo):
    """Lanza el DAG en modo automático y espera su resultado. Falla si no termina en success."""
    run_id = f"prueba_scd2_{sufijo}_{uuid.uuid4().hex[:6]}"
    conf = json.dumps({"selector": {"mode": "auto"}})
    _ejecutar("docker", "compose", "exec", "-T", "airflow-scheduler", "airflow", "dags", "trigger", "medicitas_olap", "--run-id", run_id, "--conf", conf)
    limite = time.monotonic() + ESPERA_DAG_SEGUNDOS
    estado = "queued"
    while time.monotonic() < limite:
        corridas = json.loads(_ejecutar("docker", "compose", "exec", "-T", "airflow-scheduler", "airflow", "dags", "list-runs", "medicitas_olap", "-o", "json"))
        estado = next((c["state"] for c in corridas if c["run_id"] == run_id), "queued")
        if estado in ("success", "failed"):
            break
        time.sleep(15)
    assert estado == "success", f"el DAG terminó en '{estado}' (ejecución {run_id})"


def versiones(practitioner_id):
    filas = warehouse(
        "SELECT profesional_sk, especialidad, "
        "date_format(vigente_desde,'yyyy-MM-dd HH:mm:ss.SSSSSS'), date_format(vigente_hasta,'yyyy-MM-dd HH:mm:ss.SSSSSS'), es_actual "
        f"FROM dim_profesional WHERE practitioner_id = '{practitioner_id}' ORDER BY vigente_desde"
    )
    return [{"sk": int(f[0]), "especialidad": f[1], "desde": f[2], "hasta": f[3], "actual": f[4] == "true"} for f in filas]


def hechos(*ids):
    lista = ", ".join(f"'{i}'" for i in ids)
    filas = warehouse(
        "SELECT appointment_id, estado, profesional_sk, version_aplicada, lote_id "
        f"FROM fact_cita WHERE appointment_id IN ({lista})"
    )
    return {f[0]: {"estado": f[1], "sk": int(f[2]), "version": int(f[3]), "lote": f[4]} for f in filas}


@pytest.fixture(scope="module")
def escenario():
    """Crea el profesional y la cita C1 en el OLTP, y deja listos los identificadores."""
    for servicio in ("spark-thrift", "airflow-scheduler"):
        if not _ejecutar("docker", "compose", "ps", "--status", "running", "-q", servicio).strip():
            pytest.fail(f"el servicio {servicio} no está corriendo; levante la pila completa primero")
    pid, c1, c2 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    # Las citas quedan en el OLTP (no se pueden borrar) y un paciente no puede tener dos citas
    # reservadas que se solapen: cada ejecución usa una hora distinta de los próximos meses.
    hora = 30 * 24 + random.randrange(0, 150 * 24)
    oltp(f"""
        INSERT INTO practitioners (id, clinic_id, user_id, user_subject, display_name, specialty_id)
        VALUES ('{pid}', '{CLINICA}', gen_random_uuid(), 'scd2-{pid[:8]}', 'Dr. Prueba SCD2 {pid[:4]}', '{ESPECIALIDAD_A}');
        INSERT INTO practitioner_services (clinic_id, practitioner_id, service_id) VALUES ('{CLINICA}', '{pid}', '{SERVICIO}');
        INSERT INTO appointments (id, clinic_id, patient_id, practitioner_id, service_id, starts_at, ends_at, created_by)
        VALUES ('{c1}', '{CLINICA}', '{PACIENTE_A}', '{pid}', '{SERVICIO}', date_trunc('hour', now()) + interval '{hora} hours', date_trunc('hour', now()) + interval '{hora} hours', 'prueba-scd2');
    """)
    return {"pid": pid, "c1": c1, "c2": c2, "hora": hora}


def test_1_primera_carga_crea_una_version_y_la_cita_la_usa(escenario):
    ejecutar_dag("carga")
    dim = versiones(escenario["pid"])
    assert len(dim) == 1, dim
    assert dim[0]["especialidad"] == "Medicina general" and dim[0]["actual"]
    assert dim[0]["desde"].startswith("1900-01-01") and dim[0]["hasta"].startswith("9999-12-31")
    h = hechos(escenario["c1"])
    assert h[escenario["c1"]]["sk"] == dim[0]["sk"]
    escenario["sk_v1"] = dim[0]["sk"]


def test_2_el_cambio_abre_una_version_y_cada_cita_conserva_la_suya(escenario):
    # Cambio de especialidad en el OLTP; después una cita nueva y la cancelación de C1.
    instante = oltp(f"""
        UPDATE practitioners SET specialty_id = '{ESPECIALIDAD_B}' WHERE id = '{escenario['pid']}';
        SELECT to_char(updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') FROM practitioners WHERE id = '{escenario['pid']}';
    """)[0][0]
    oltp(f"""
        INSERT INTO appointments (id, clinic_id, patient_id, practitioner_id, service_id, starts_at, ends_at, created_by)
        VALUES ('{escenario['c2']}', '{CLINICA}', '{PACIENTE_B}', '{escenario['pid']}', '{SERVICIO}', date_trunc('hour', now()) + interval '{escenario['hora'] + 1} hours', date_trunc('hour', now()) + interval '{escenario['hora'] + 1} hours', 'prueba-scd2');
        UPDATE appointments SET status = 'cancelled', closed_by = 'prueba-scd2', closed_at = now(),
               cancellation_reason = 'prueba de SCD2' WHERE id = '{escenario['c1']}';
    """)
    ejecutar_dag("cambio")

    dim = versiones(escenario["pid"])
    assert [v["especialidad"] for v in dim] == ["Medicina general", "Cardiología"], dim
    v1, v2 = dim
    # Sin solapes ni huecos, una sola versión actual y la clave de la primera versión no cambia.
    assert v1["hasta"] == v2["desde"]
    assert v2["hasta"].startswith("9999-12-31") and v2["actual"] and not v1["actual"]
    assert v1["sk"] == escenario["sk_v1"] and v2["sk"] != v1["sk"]
    # La versión nueva abre exactamente en el instante en que el OLTP registró el cambio.
    assert v2["desde"] == instante

    h = hechos(escenario["c1"], escenario["c2"])
    # C1 (creada antes del cambio) conserva la versión 1 aunque ahora esté cancelada.
    assert h[escenario["c1"]]["estado"] == "cancelled" and h[escenario["c1"]]["sk"] == v1["sk"]
    assert h[escenario["c1"]]["version"] == 2
    # C2 (creada después del cambio) toma la versión 2.
    assert h[escenario["c2"]]["estado"] == "booked" and h[escenario["c2"]]["sk"] == v2["sk"]
    escenario["dim"] = dim
    escenario["hechos"] = h


def test_3_repetir_el_cambio_y_el_lote_no_crea_versiones_ni_mueve_citas(escenario):
    # Mismo valor de especialidad: el OLTP actualiza updated_at, pero no hay cambio descriptivo.
    oltp(f"UPDATE practitioners SET specialty_id = '{ESPECIALIDAD_B}' WHERE id = '{escenario['pid']}';")
    ejecutar_dag("repeticion")

    assert versiones(escenario["pid"]) == escenario["dim"]
    h = hechos(escenario["c1"], escenario["c2"])
    assert h == escenario["hechos"]
    cantidad = warehouse(f"SELECT count(*) FROM fact_cita WHERE appointment_id IN ('{escenario['c1']}', '{escenario['c2']}')")
    assert cantidad == [["2"]]
