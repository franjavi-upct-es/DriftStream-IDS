# tests/unit/test_deploy_assets.py
"""Deployment files agree with the code (T5.1).

* every compose image is pinned by digest and listed in ``IMAGES.lock``;
* every published port binds to 127.0.0.1 (ARCHITECTURE.md §13.8);
* ``create-topics.sh`` creates exactly :data:`TOPICS`, with their
  retention;
* the Spark Kafka connector matches the installed PySpark version;
* the Grafana dashboard is valid JSON;
* the MLflow champion store round-trips against a local SQLite registry.
"""

from __future__ import annotations

import json
import re
from importlib.metadata import version
from pathlib import Path

import pytest
import yaml

from driftstream.deploy.topics import TOPICS

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "deploy" / "docker"


def _compose() -> dict[str, object]:
    data = yaml.safe_load((DOCKER / "docker-compose.yml").read_text())
    assert isinstance(data, dict)
    return data


def _lock() -> dict[str, str]:
    out = {}
    for line in (DOCKER / "IMAGES.lock").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, ref = line.split()
            out[name] = ref
    return out


def test_compose_images_are_pinned_and_locked() -> None:
    lock = set(_lock().values())
    services = _compose()["services"]
    assert isinstance(services, dict)
    for name, svc in services.items():
        image = svc.get("image") or ""
        if "build" in svc:  # driftstream-spark: its bases are locked
            continue
        assert re.fullmatch(r".+@sha256:[0-9a-f]{64}", image), name
        assert image in lock, f"{name}: {image} missing from IMAGES.lock"
    dockerfile = (DOCKER / "Dockerfile.spark").read_text()
    bases = re.findall(r"^ARG \w+_IMAGE=(\S+)", dockerfile, re.M)
    assert bases, "Dockerfile.spark has no pinned base image arguments"
    for base in bases:
        assert re.fullmatch(r".+@sha256:[0-9a-f]{64}", base), base
        assert base in lock


def test_every_port_binds_to_localhost() -> None:
    services = _compose()["services"]
    assert isinstance(services, dict)
    for name, svc in services.items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name}: {port}"


def test_core_profile_has_the_t51_services() -> None:
    services = _compose()["services"]
    assert isinstance(services, dict)
    core = {n for n, s in services.items() if "core" in s.get("profiles", [])}
    assert core == {
        "kafka",
        "kafka-init",
        "mlflow",
        "spark-master",
        "spark-worker",
    }


def test_create_topics_script_matches_topic_specs() -> None:
    script = (DOCKER / "kafka" / "create-topics.sh").read_text()
    found = {
        m.group(1): int(m.group(2)) * 86_400_000
        for m in re.finditer(
            r"^create (\S+)\s+\$\(\((\d+) \* DAY\)\)", script, re.M
        )
    }
    assert found == {name: spec.retention_ms for name, spec in TOPICS.items()}


def test_spark_kafka_connector_matches_pyspark() -> None:
    pyspark = pytest.importorskip("pyspark")
    assert pyspark.__version__ == version("pyspark")
    stream = yaml.safe_load(
        (ROOT / "configs" / "stream" / "local.yaml").read_text()
    )
    assert stream["spark_packages"].endswith(f"_2.13:{pyspark.__version__}")
    dockerfile = (DOCKER / "Dockerfile.spark").read_text()
    assert f"spark-sql-kafka-0-10_2.13-{pyspark.__version__}.jar" in dockerfile


def test_grafana_dashboard_is_valid() -> None:
    dash = json.loads(
        (DOCKER / "grafana" / "dashboards" / "driftstream.json").read_text()
    )
    assert dash["uid"] == "driftstream"
    titles = {p["title"] for p in dash["panels"]}
    assert any("lag" in t.lower() for t in titles)
    assert any("alarm" in t.lower() for t in titles)


def test_mlflow_champion_store_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("mlflow")
    monkeypatch.chdir(tmp_path)  # artefacts default to ./mlruns
    from driftstream.deploy.registry_mlflow import (  # noqa: PLC0415
        MlflowChampionStore,
    )

    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    import mlflow  # noqa: PLC0415

    mlflow.set_tracking_uri(uri)
    writer = MlflowChampionStore(uri, "m-test", writer=True)
    reader = MlflowChampionStore(uri, "m-test")
    assert reader.pointer() is None
    writer.publish(1, 0, b"warm", {"n_train": 0})
    writer.publish(1, 1, b"rev1", {})
    assert reader.pointer() == (1, 1)
    assert reader.load((1, 1)) == b"rev1"
    writer.publish(2, 0, b"v2", {"candidate_f1": 0.9})
    assert reader.pointer() == (2, 0)
    assert reader.load((2, 0)) == b"v2"
    import pickle  # noqa: PLC0415

    clone = pickle.loads(pickle.dumps(reader))
    assert clone.pointer() == (2, 0)
