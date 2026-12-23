# src/driftstream/deploy/registry_mlflow.py
"""MLflow Model Registry implementation of the champion store (§14.2).

Layout in MLflow, for registered model ``<model_name>``:

* one tracking run per stream run holds every snapshot as an artefact
  ``models/v<version>/r<revision>.pkl`` and the gate metrics;
* every promotion creates a **model version** (tag ``driftstream_version``)
  and moves the alias ``champion`` to it;
* a new revision of an online learner only updates the ``revision`` tag
  of the champion model version, so the registry holds one entry per
  promotion, not one per label.

The scorer reads the alias and the tag once per micro-batch, and downloads
a snapshot only when the pointer changed. ``mlflow`` is imported lazily
(``uv sync --extra stream``).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from driftstream.deploy.champion import Pointer

__all__ = ["MlflowChampionStore"]

_ALIAS = "champion"
_TAG_VERSION = "driftstream_version"
_TAG_REVISION = "revision"


def _artifact(pointer: Pointer) -> tuple[str, str]:
    folder = f"models/v{pointer[0]:04d}"
    return folder, f"r{pointer[1]:06d}.pkl"


class MlflowChampionStore:
    """Champion store backed by an MLflow tracking server + registry.

    Args:
        tracking_uri: MLflow tracking URI (``http://127.0.0.1:5000`` for
            the compose service, or ``sqlite:///...`` in tests).
        model_name: Registered model name (one per stream run).
        experiment: Tracking experiment of the publishing run.
        writer: Create the publishing run (the updater); readers (the
            scorer) only resolve the alias.
    """

    def __init__(
        self,
        tracking_uri: str,
        model_name: str,
        *,
        experiment: str = "driftstream-stream",
        writer: bool = False,
    ) -> None:
        try:
            from mlflow.tracking import MlflowClient  # noqa: PLC0415
        except ImportError as err:  # pragma: no cover - env-dependent
            raise RuntimeError(
                "the MLflow registry needs mlflow: uv sync --extra stream"
            ) from err
        self.client = MlflowClient(tracking_uri=tracking_uri)
        self.model_name = model_name
        self.run_id: str | None = None
        self._mv: dict[int, str] = {}
        if writer:
            self._init_writer(experiment)

    def __getstate__(self) -> dict[str, Any]:
        """Pickle without the client (recreated on unpickling)."""
        return {
            "uri": self.client.tracking_uri,
            "model_name": self.model_name,
            "run_id": self.run_id,
            "mv": dict(self._mv),
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        """Recreate the client in the new process."""
        from mlflow.tracking import MlflowClient  # noqa: PLC0415

        self.client = MlflowClient(tracking_uri=state["uri"])
        self.model_name = state["model_name"]
        self.run_id = state["run_id"]
        self._mv = state["mv"]

    def _init_writer(self, experiment: str) -> None:
        exp = self.client.get_experiment_by_name(experiment)
        exp_id = (
            exp.experiment_id
            if exp is not None
            else self.client.create_experiment(experiment)
        )
        if not self.client.search_registered_models(
            filter_string=f"name = '{self.model_name}'"
        ):
            self.client.create_registered_model(self.model_name)
        run = self.client.create_run(
            exp_id, tags={"mlflow.runName": self.model_name}
        )
        self.run_id = run.info.run_id

    def publish(
        self, version: int, revision: int, blob: bytes, meta: dict[str, Any]
    ) -> None:
        """Log the snapshot; register it if it is a new version.

        Raises:
            RuntimeError: If the store was opened read-only.
        """
        if self.run_id is None:
            raise RuntimeError("store opened without writer=True")
        folder, name = _artifact((version, revision))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(blob)
            self.client.log_artifact(self.run_id, str(path), folder)
        if revision == 0 or version not in self._mv:
            run = self.client.get_run(self.run_id)
            mv = self.client.create_model_version(
                self.model_name,
                source=f"{run.info.artifact_uri}/{folder}",
                run_id=self.run_id,
                tags={
                    _TAG_VERSION: str(version),
                    _TAG_REVISION: str(revision),
                },
            )
            self._mv[version] = str(mv.version)
            for key, value in meta.items():
                if isinstance(value, int | float):
                    self.client.log_metric(
                        self.run_id, f"v{version}_{key}", float(value)
                    )
            self.client.set_registered_model_alias(
                self.model_name, _ALIAS, self._mv[version]
            )
        else:
            self.client.set_model_version_tag(
                self.model_name,
                self._mv[version],
                _TAG_REVISION,
                str(revision),
            )

    def pointer(self) -> Pointer | None:
        """The champion's ``(version, revision)``, if any."""
        try:
            mv = self.client.get_model_version_by_alias(
                self.model_name, _ALIAS
            )
        except Exception:  # no alias yet (mlflow raises MlflowException)
            return None
        return int(mv.tags[_TAG_VERSION]), int(mv.tags.get(_TAG_REVISION, 0))

    def load(self, pointer: Pointer) -> bytes:
        """Download one snapshot of the champion's run."""
        mv = self.client.get_model_version_by_alias(self.model_name, _ALIAS)
        folder, name = _artifact(pointer)
        if mv.run_id is None:
            raise RuntimeError("champion model version has no run")
        with tempfile.TemporaryDirectory() as tmp:
            local = self.client.download_artifacts(
                mv.run_id, f"{folder}/{name}", tmp
            )
            return Path(local).read_bytes()
