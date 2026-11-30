# src/driftstream/learners/static.py
"""Static learner (re-export): fitted on warm-up, never updated.

The implementation shares the HGB code path of
:mod:`driftstream.learners.batch`; this module keeps the import path of
``configs/learner/static.yaml``.
"""

from __future__ import annotations

from driftstream.learners.batch import StaticLearner

__all__ = ["StaticLearner"]
