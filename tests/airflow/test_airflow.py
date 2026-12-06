"""Prueba con API, scheduler, LocalExecutor y PostgreSQL reales, sin jobs ficticios."""

from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from types import SimpleNamespace

import requests

from medicitas_pipeline.dag import build_dag
from medicitas_pipeline.runtime import (InvalidSelection, PendingIntegration, execute_stage, external_stage,
                                       run_command, run_directory, save, select_batches, selection_reference,
                                       validate_selector)


class DefinitionTests(unittest.TestCase):
    def test_import_is_light_and_dependencies_are_explicit(self):
        result = subprocess.run([sys.executable, "-c",
            "from airflow.sdk import DAG; import sys; before=set(sys.modules); "
            "from medicitas_pipeline.dag import build_dag; d=build_dag(); "
            "assert 'pyarrow' not in (set(sys.modules)-before); assert 'extract.runner' not in sys.modules; print(d.dag_id)"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        dag = build_dag()
        self.assertEqual(set(dag.task_ids), {"extract", "transform", "validate", "load"})
        for left, right in zip(["extract", "transform", "validate"], ["transform", "validate", "load"]):
            self.assertEqual(dag.get_task(left).downstream_task_ids, {right})
        self.assertEqual(dag.get_task("load").downstream_task_ids, set())
        self.assertEqual(dag.max_active_runs, 1)
        self.assertEqual(dag.max_active_tasks, 1)
        for task in dag.tasks:
            self.assertEqual(task.retries, 2)
            self.assertEqual(task.trigger_rule, "all_success")
        periodic = build_dag("definition_schedule", schedule="0 * * * *")
        self.assertIsNotNone(periodic.timetable)

    def test_selector_validation(self):
        valid = [{"mode": "auto"}, {"mode": "batch", "batch_id": "lote_20261205T000000.000001Z"},
                 {"mode": "period", "from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z"}]
        for selector in valid:
            self.assertEqual(validate_selector(selector), selector)
        for selector in [None, {}, {"mode": "other"}, {"mode": "auto", "command": "evil"},
                         {"mode": "batch", "batch_id": "../../outside"},
                         {"mode": "period", "from": "2026-12-02T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
                         {"mode": "period", "from": "2026-12-01", "to": "2026-12-02"}]:
            with self.subTest(selector=selector), self.assertRaises(InvalidSelection):
                validate_selector(selector)

    def test_pending_adapter_never_succeeds(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            save(directory / "selection.json", {"batch_ids": []})
            reference = selection_reference(directory)
            for stage in ("transform", "validate", "load"):
                with self.subTest(stage=stage), self.assertRaises(PendingIntegration):
                    external_stage(directory, stage, reference)

    def test_exit_zero_without_report_is_not_success(self):
        variable = "MEDICITAS_TRANSFORM_COMMAND"
        previous = os.environ.get(variable)
        try:
            with tempfile.TemporaryDirectory() as directory:
                directory = Path(directory)
                save(directory / "selection.json", {"batch_ids": []})
                for command in (["/bin/true"], ["/bin/false"]):
                    os.environ[variable] = json.dumps(command)
                    with self.subTest(command=command), self.assertRaises(RuntimeError):
                        external_stage(directory, "transform", selection_reference(directory))
                self.assertFalse((directory / "transform.json").exists())
        finally:
            if previous is None:
                os.environ.pop(variable, None)
            else:
                os.environ[variable] = previous

    def test_timeout_terminates_local_descendants(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            code = ("import subprocess,sys,time; from pathlib import Path; "
                    "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                    "Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)")
            with self.assertRaises(subprocess.TimeoutExpired):
                run_command([sys.executable, "-c", code, str(pid_file)], timeout=2)
            child = pid_file.read_text()
            status = Path("/proc") / child / "stat"
            self.assertTrue(not status.exists() or status.read_text().split()[2] == "Z")

    def test_task_interruption_records_failure_without_publication(self):
        variables = ("MEDICITAS_RUNS_DIR", "MEDICITAS_TRANSFORM_COMMAND")
        previous = {key: os.environ.get(key) for key in variables}
        handler = signal.getsignal(signal.SIGALRM)
        def interrupt(signum, frame):
            raise KeyboardInterrupt("interrupción de prueba")
        try:
            with tempfile.TemporaryDirectory() as root:
                os.environ[variables[0]] = root
                os.environ[variables[1]] = json.dumps([sys.executable, "-c", "import time; time.sleep(60)"])
                directory = run_directory("interruption_check", "run")
                save(directory / "selection.json", {"batch_ids": []})
                context = {"dag": SimpleNamespace(dag_id="interruption_check"), "run_id": "run",
                           "ti": SimpleNamespace(try_number=1)}
                signal.signal(signal.SIGALRM, interrupt)
                signal.alarm(1)
                with self.assertRaises(KeyboardInterrupt):
                    execute_stage("transform", context, selection_reference(directory))
                metric = json.loads((directory / "transform-attempt-1.json").read_text())
                self.assertEqual(metric["work_status"], "failed")
                self.assertEqual(metric["error_type"], "KeyboardInterrupt")
                self.assertIsNone(metric["rows_applied"])
                self.assertFalse((directory / "transform.json").exists())
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, handler)
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class SchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = os.environ["MEDICITAS_API_URL"]
        cls.session = requests.Session()
        response = cls.session.post(cls.api + "/auth/token", json={
            "username": "airflow", "password": os.environ["MEDICITAS_AIRFLOW_ADMIN_PASSWORD"]}, timeout=15)
        response.raise_for_status()
        cls.session.headers["Authorization"] = "Bearer " + response.json()["access_token"]
        cls.prefix = "check_" + uuid.uuid4().hex[:10]
        cls.wait(lambda: cls.request("GET", "/dags").get("dags") and
                 {"medicitas_olap", "medicitas_scheduled_check"} <=
                 {d["dag_id"] for d in cls.request("GET", "/dags")["dags"]}, 120)
        cls.request("PATCH", "/dags/medicitas_olap", {"is_paused": False})

    @classmethod
    def tearDownClass(cls):
        cls.request("PATCH", "/dags/medicitas_olap", {"is_paused": True})
        cls.request("PATCH", "/dags/medicitas_scheduled_check", {"is_paused": True})
        cls.session.close()

    @classmethod
    def request(cls, method, path, payload=None):
        response = cls.session.request(method, cls.api + "/api/v2" + path, json=payload, timeout=20)
        if not response.ok:
            raise AssertionError(f"API {method} {path}: {response.status_code} {response.text[:500]}")
        return response.json()

    @staticmethod
    def wait(predicate, timeout=120):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(1)
        raise AssertionError("Tiempo agotado esperando al scheduler real")

    def trigger(self, name, selector, dag="medicitas_olap"):
        run_id = self.prefix + "_" + name
        self.request("POST", f"/dags/{dag}/dagRuns", {"dag_run_id": run_id,
                     "logical_date": datetime.now(timezone.utc).isoformat(), "conf": {"selector": selector}})
        return run_id

    def states(self, run_id, dag="medicitas_olap"):
        rows = self.request("GET", f"/dags/{dag}/dagRuns/{run_id}/taskInstances")["task_instances"]
        return {r["task_id"]: r["state"] for r in rows}

    def finish_pending(self, run_id, dag="medicitas_olap"):
        result = self.wait(lambda: (r if (r := self.request("GET", f"/dags/{dag}/dagRuns/{run_id}"))["state"] == "failed" else None))
        self.assertEqual(self.states(run_id, dag), {"extract": "success", "transform": "failed",
                                                 "validate": "upstream_failed", "load": "upstream_failed"})
        print("REAL_DAG_RESULT " + json.dumps({"run_id": run_id, "state": result["state"],
              "tasks": self.states(run_id, dag), "start_date": result["start_date"], "end_date": result["end_date"]}))
        return run_directory(dag, run_id)

    @staticmethod
    def raw_hashes():
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in Path("/data/raw").glob("batch_id=*/**/*") if p.is_file()}

    def test_01_manual_run_real_extract_and_pending_downstream(self):
        run_id = self.trigger("manual", {"mode": "auto"})
        directory = self.finish_pending(run_id)
        selection = json.loads((directory / "selection.json").read_text())
        self.assertEqual(selection["rows_read"], 39)
        self.assertEqual(len(selection["batch_ids"]), 1)
        extraction = json.loads(next(directory.glob("extract-attempt-*.json")).read_text())
        transform = json.loads(next(directory.glob("transform-attempt-*.json")).read_text())
        self.assertEqual(extraction["rows_read"], 39)
        self.assertGreater(extraction["elapsed_seconds"], 0)
        self.assertIsNone(transform["rows_valid"])
        self.assertIsNone(transform["rows_rejected"])
        self.assertIsNone(transform["rows_applied"])
        self.assertFalse((directory / "load.json").exists())
        self.assertFalse(Path("/data/warehouse").exists())
        references = self.request("GET", f"/dags/medicitas_olap/dagRuns/{run_id}/taskInstances/extract/xcomEntries")
        self.assertTrue(references["xcom_entries"])

    def test_02_replay_batch_and_period_do_not_extract_or_change_checkpoint(self):
        manifests = sorted(Path("/data/raw").glob("batch_id=*/_MANIFEST.json"))
        first = json.loads(manifests[0].read_text())
        before, checkpoint = self.raw_hashes(), Path("/data/state/extraction.json").read_bytes()
        for name, selector in [("batch", {"mode": "batch", "batch_id": first["batch_id"]}),
                               ("period", {"mode": "period", "from": "2000-01-01T00:00:00Z", "to": first["window_to"]})]:
            with self.subTest(mode=name):
                run_id = self.trigger(name, selector)
                directory = self.finish_pending(run_id)
                self.assertEqual(json.loads((directory / "selection.json").read_text())["batch_ids"], [first["batch_id"]])
                self.assertEqual(self.raw_hashes(), before)
                self.assertEqual(Path("/data/state/extraction.json").read_bytes(), checkpoint)

    def test_03_bad_params_rejected_and_nonexistent_batch_blocks_all(self):
        response = self.session.post(self.api + "/api/v2/dags/medicitas_olap/dagRuns", json={
            "dag_run_id": self.prefix + "_bad_param", "logical_date": datetime.now(timezone.utc).isoformat(),
            "conf": {"selector": {"mode": "batch", "batch_id": "../../outside"}}}, timeout=15)
        self.assertIn(response.status_code, (400, 422))
        checkpoint = Path("/data/state/extraction.json").read_bytes()
        run_id = self.trigger("missing", {"mode": "batch", "batch_id": "lote_20000101T000000Z"})
        self.wait(lambda: self.request("GET", f"/dags/medicitas_olap/dagRuns/{run_id}")["state"] == "failed")
        self.assertEqual(self.states(run_id), {"extract": "failed", "transform": "upstream_failed",
                                              "validate": "upstream_failed", "load": "upstream_failed"})
        self.assertEqual(Path("/data/state/extraction.json").read_bytes(), checkpoint)

    def test_04_real_retry_and_max_one_active_run(self):
        with Path("/data/state/extraction.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            first = self.trigger("retry", {"mode": "auto"})
            self.wait(lambda: self.states(first).get("extract") == "up_for_retry")
            second = self.trigger("queued", {"mode": "auto"})
            runs = self.request("GET", "/dags/medicitas_olap/dagRuns?limit=100")["dag_runs"]
            self.assertEqual(sum(r["state"] == "running" for r in runs), 1)
            self.assertEqual(next(r for r in runs if r["dag_run_id"] == second)["state"], "queued")
            fcntl.flock(lock, fcntl.LOCK_UN)
        directory = self.finish_pending(first)
        attempts = [json.loads(p.read_text()) for p in directory.glob("extract-attempt-*.json")]
        self.assertTrue(any(m["work_status"] == "failed" for m in attempts))
        self.assertTrue(any(m["work_status"] == "completed" for m in attempts))
        self.assertGreaterEqual(len(attempts), 2)
        self.finish_pending(second)
        # Auto reenvía todo el histórico: el fallo de la carga anterior no pierde lotes.
        selection = json.loads((run_directory("medicitas_olap", second) / "selection.json").read_text())
        self.assertEqual(selection["batch_ids"], [p.name.removeprefix("batch_id=") for p in sorted(Path("/data/raw").glob("batch_id=*"))])

    def test_05_recovery_between_publication_and_selection(self):
        # Una intención persistida + extractor real terminado representa la caída
        # antes de guardar la selección. Se usa el mismo run_id al activar Airflow.
        run_id = self.prefix + "_recover"
        directory = run_directory("medicitas_olap", run_id)
        baseline = sorted(Path("/data/raw").glob("batch_id=*"))[-1].name.removeprefix("batch_id=")
        save(directory / "intent.json", {"selector": {"mode": "auto"}, "baseline": baseline})
        process = subprocess.run(["/opt/extractor/bin/python", "-m", "extract", "run"], capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        published = json.loads(process.stdout)["batch_id"]
        before = self.raw_hashes()
        self.assertEqual(self.trigger("recover", {"mode": "auto"}), run_id)
        self.finish_pending(run_id)
        selected = json.loads((directory / "selection.json").read_text())
        self.assertEqual(selected["batch_ids"][-1], published)
        self.assertEqual(before, self.raw_hashes())
        # Volver a entrar a la selección tampoco cambia la identidad de entrada.
        reference = select_batches(directory, {"mode": "auto"})
        self.assertLess(len(json.dumps(reference)), 500)
        self.assertEqual(before, self.raw_hashes())

    def test_06_real_scheduled_run(self):
        dag = "medicitas_scheduled_check"
        self.request("PATCH", f"/dags/{dag}", {"is_paused": False})
        try:
            run = self.wait(lambda: next(iter(self.request("GET", f"/dags/{dag}/dagRuns")["dag_runs"]), None), 90)
            self.assertEqual(run["run_type"], "scheduled")
            self.finish_pending(run["dag_run_id"], dag)
        finally:
            self.request("PATCH", f"/dags/{dag}", {"is_paused": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
