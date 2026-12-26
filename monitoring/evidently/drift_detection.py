"""Compatibility API; the shared Airflow runtime now executes Evidently plus SciPy.

The implementation is shared with the Airflow runtime to avoid pulling
Evidently's legacy Pydantic 1 dependency into the API/test environment.
"""

from monitoring.airflow_drift import is_in_cooldown, run_drift_check

__all__ = ["is_in_cooldown", "run_drift_check"]
