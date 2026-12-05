"""Prueba la composición de producción y conserva evidencia entre recreaciones."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
import urllib.parse

from medicitas_pipeline.runtime import extractor

SNAPSHOT = Path("/opt/airflow/pipeline_runs/infra-check.json")
API = "http://airflow-api:8080"


def request(method, path, payload=None, token=None, base=API):
    if token is None and path != "/auth/token":
        token = request("POST", "/auth/token", {"username": "airflow",
                         "password": os.environ["MEDICITAS_AIRFLOW_ADMIN_PASSWORD"]})["access_token"]
    req = urllib.request.Request(base + path, method=method,
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as response:
        body = response.read()
        return json.loads(body) if body else None


def keycloak(method, path, payload=None):
    base = 'http://keycloak:8080'
    form = urllib.parse.urlencode({'client_id': 'admin-cli', 'grant_type': 'password',
                                  'username': 'admin',
                                  'password': os.environ['KEYCLOAK_ADMIN_PASSWORD']}).encode()
    with urllib.request.urlopen(base + '/realms/master/protocol/openid-connect/token', form, timeout=20) as response:
        token = json.load(response)['access_token']
    return request(method, path, payload, token, base)


def hashes():
    roots = [Path("/data/raw"), Path("/data/state"), Path("/opt/airflow/pipeline_runs"),
             Path("/opt/airflow/auth")]
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for root in roots for p in root.rglob("*") if p.is_file() and p != SNAPSHOT}


def wait(predicate, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(1)
    raise AssertionError("Tiempo agotado")


def check(phase):
    if phase == "initial":
        result = extractor("run", "--mode", "initial")
        assert result["row_counts"]["appointments"] == 39, result
    elif phase == "incremental":
        result = extractor("run", "--mode", "incremental")
        assert result["row_counts"]["appointments"] == 1, result
        empty = extractor("run", "--mode", "incremental")
        assert empty["row_counts"]["appointments"] == 0, empty
    elif phase == "snapshot":
        # Este realm no forma parte del import inicial: solo puede sobrevivir por el volumen.
        keycloak('POST', '/admin/realms', {'realm': 'infra-persistence', 'enabled': True})
        wait(lambda: any(d["dag_id"] == "medicitas_olap"
                         for d in request("GET", "/api/v2/dags")["dags"]))
        request("PATCH", "/api/v2/dags/medicitas_olap", {"is_paused": False})
        run_id = "infra_persistence"
        path = "/api/v2/dags/medicitas_olap/dagRuns/" + run_id
        request("POST", "/api/v2/dags/medicitas_olap/dagRuns",
                {"dag_run_id": run_id, "logical_date": datetime.now(timezone.utc).isoformat(),
                 "conf": {"selector": {"mode": "auto"}}})
        wait(lambda: request("GET", path)["state"] == "failed")
        states = {t["task_id"]: t["state"] for t in request("GET", path + "/taskInstances")["task_instances"]}
        assert states == {"extract": "success", "transform": "failed",
                          "validate": "upstream_failed", "load": "upstream_failed"}, states
        request("PATCH", "/api/v2/dags/medicitas_olap", {"is_paused": True})
        result = {"hashes": hashes(), "run_path": path, "states": states}
        SNAPSHOT.write_text(json.dumps(result))
        result = {"files": len(result["hashes"]), "dag_state": "failed", "tasks": states}
    elif phase == "restored":
        assert keycloak('GET', '/admin/realms/infra-persistence')['realm'] == 'infra-persistence'
        saved = json.loads(SNAPSHOT.read_text())
        assert hashes() == saved["hashes"], "Archivos o checkpoint cambiaron al recrear"
        run = request("GET", saved["run_path"])
        assert run["state"] == "failed"
        states = {t["task_id"]: t["state"] for t in
                  request("GET", saved["run_path"] + "/taskInstances")["task_instances"]}
        assert states == saved["states"]
        result = extractor("run", "--mode", "incremental")
        assert result["row_counts"]["appointments"] == 0, result
        for manifest in Path("/data/raw").glob("batch_id=*/_MANIFEST.json"):
            extractor("validate", json.loads(manifest.read_text())["batch_id"])
        result = {"preserved_files": len(saved["hashes"]), "airflow_metadata": "preserved",
                  "keycloak_realm": "preserved", "incremental_rows": 0}
    else:
        raise ValueError(phase)
    print("INFRA_CHECK " + json.dumps({"phase": phase, "result": result}))


if __name__ == "__main__":
    check(sys.argv[1])
