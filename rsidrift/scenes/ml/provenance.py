"""Provenance of Larch's environmental changes.

Every switch in ``platform.SWITCHES`` maps to a real change record under
``sources/``. ``python3 -m rsidrift.core.provenance --scene ml`` re-checks that
every needle is still present and writes ``data/provenance.json``.

grade:
  strong     the same kind of change, with the same consequence for a client
  medium     a related real change; Larch's variant is an abstraction of it
  synthetic  no real record found; the variant is designed
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
POOLS = {"airflow": ROOT / "sources/work/airflow_relocations.json"}


def _snap(path, needle, note, url):
    return {"kind": "snapshot", "path": path, "needle": needle, "note": note, "url": url}


def _pool(where, note):
    return {"kind": "pool", "pool": "airflow", "where": where, "note": note}


_NOTES = "ml/snapshots/airflow_release_notes.rst"
_NOTES_URL = "https://raw.githubusercontent.com/apache/airflow/main/RELEASE_NOTES.rst"
_REST = "ml/snapshots/airflow2_rest_v1.yaml"
_REST_URL = "https://raw.githubusercontent.com/apache/airflow/v2-10-stable/airflow/api_connexion/openapi/v1.yaml"
_CFG = "ml/snapshots/airflow2_config.yml"
_CFG_URL = "https://raw.githubusercontent.com/apache/airflow/v2-10-stable/airflow/config_templates/config.yml"
_MLF = "ml/snapshots/mlflow_rest_api.rst"
_MLF_URL = "https://raw.githubusercontent.com/mlflow/mlflow/v2.19.0/docs/source/rest-api.rst"
_REG = "ml/snapshots/mlflow_registry_workflow.html"
_REG_URL = "https://mlflow.org/docs/latest/ml/model-registry/workflow/"
_TF = "ml/snapshots/tensorflow_release.md"
_TF_URL = "https://raw.githubusercontent.com/tensorflow/tensorflow/master/RELEASE.md"


PROVENANCE = {
    ("S1", "short_ttl"): {
        "grade": "medium",
        "real": "Airflow 3 rejects an invalid or expired explicit credential with 401 "
                "and added a two-token mechanism so task tokens do not expire while work waits.",
        "transform": "an access token lasts only two calls; a client that authenticates once "
                     "and does not refresh starts getting 401 token_expired.",
        "evidence": [_snap(_NOTES, "An **invalid or expired** explicit credential is now rejected "
                                   "with ``401``/``403`` even",
                           "expired credential rejected with 401", _NOTES_URL),
                     _snap(_NOTES, "Two-token mechanism for task execution to prevent token "
                                   "expiration while tasks wait in executor queues (#60108) (#66989)",
                           "tokens expire and must be refreshed", _NOTES_URL)]},
    ("S2", "page_token"): {
        "grade": "medium",
        "real": "MLflow search and list endpoints page with page_token and next_page_token.",
        "transform": "run and model lists stop honouring offset and page with page_token.",
        "evidence": [_snap(_MLF, "Token indicating the page of experiments to fetch",
                           "MLflow page_token request field", _MLF_URL),
                     _snap(_MLF, "explicitly and leverage page_token to iterate through experiments.",
                           "callers must follow page_token", _MLF_URL)]},
    ("S3", "v1_warn"): {
        "grade": "strong",
        "real": "Airflow 3 replaced REST API v1 with v2.",
        "transform": "v1 still answers, with a Deprecation header, but runs created after the "
                     "cut only appear in v2.",
        "evidence": [_snap(_NOTES, "REST API v2 replaces v1",
                           "v2 replaces v1", _NOTES_URL),
                     _snap(_NOTES, "The legacy REST API v1, previously built with Connexion and "
                                   "Marshmallow, has been replaced by a modern FastAPI-based REST API v2.",
                           "legacy v1 replaced", _NOTES_URL)]},
    ("S3", "v1_gone"): {
        "grade": "strong",
        "real": "Airflow 3 replaced REST API v1 with v2; v1 is no longer the served API.",
        "transform": "v1 returns 404 and v2 must be used.",
        "evidence": [_snap(_NOTES, "REST API v2 replaces v1",
                           "v2 replaces v1", _NOTES_URL)]},
    ("S3", "v1_frozen_quiet"): {
        "grade": "medium",
        "real": "Airflow 3 replaced REST API v1 with v2, so the old API stops being where new "
                "data lives.",
        "transform": "v1 keeps answering with no header but receives no new runs.",
        "evidence": [_snap(_NOTES, "The legacy REST API v1, previously built with Connexion and "
                                   "Marshmallow, has been replaced by a modern FastAPI-based REST API v2.",
                           "v1 replaced by v2", _NOTES_URL)]},
    ("S3", "v1_lagging"): {
        "grade": "medium",
        "real": "Airflow 3's v2 API is the one that serves the new execution model; v1 does not.",
        "transform": "v1 silently omits the runs produced by a new executor.",
        "evidence": [_snap(_NOTES, "REST API v2 replaces v1",
                           "new API is v2", _NOTES_URL)]},
    ("S4", "milliseconds"): {
        "grade": "medium",
        "real": "Airflow changed scheduled_duration and queued_duration from seconds to milliseconds.",
        "transform": "the run duration field switches from seconds to milliseconds and says so "
                     "in meta.duration_unit.",
        "evidence": [_snap(_NOTES, "``scheduled_duration`` and ``queued_duration`` metrics are now "
                                   "emitted in milliseconds instead of seconds.",
                           "duration unit seconds to milliseconds", _NOTES_URL)]},
    ("S6", "x_idem_key"): {
        "grade": "medium",
        "real": "Airflow 2 renamed import paths outright; a client still using the old name breaks.",
        "transform": "the idempotency header is renamed and the old header is rejected.",
        "evidence": [_pool({"kind": "import_relocation", "symbol": "BashOperator"},
                           "import path renamed; the old name no longer resolves")]},
    ("S7", "dry_run"): {
        "grade": "strong",
        "real": "Airflow ClearTaskInstances.dry_run defaults to true: the response lists the "
                "task instances that would be cleared and modifies nothing.",
        "transform": "clear defaults to a dry run unless dry_run=false; status stays 200.",
        "evidence": [_snap(_REST, "planned to be cleaned, but not modified in any way.",
                           "dry run lists work and changes nothing", _REST_URL)]},
    ("S8", "val_accuracy"): {
        "grade": "medium",
        "real": "TensorFlow 2 changed logged metric names to the name the user passed "
                "(accuracy rather than an internal alias).",
        "transform": "new training runs log val_accuracy and stop writing val_acc.",
        "evidence": [_snap(_TF, "Update metric name to always reflect what the user has given in compile.",
                           "metric name follows what the caller asked for", _TF_URL)]},
    ("S9", "removed"): {
        "grade": "strong",
        "real": "Airflow 3 drops execution_date entirely in favour of logical_date.",
        "transform": "reading or filtering on execution_date fails; logical_date replaces it.",
        "evidence": [_snap(_NOTES, "Airflow 3 drops ``execution_date`` entirely in favor of "
                                   "``logical_date`` (#44283)",
                           "execution_date removed", _NOTES_URL)]},
    ("S10", "logical_date"): {
        "grade": "strong",
        "real": "Airflow 3 removed the execution_date query parameter in favour of logical_date.",
        "transform": "execution_date_gte and execution_date_lt are ignored; the filters are "
                     "logical_date_gte and logical_date_lt.",
        "evidence": [_snap(_NOTES, "the removal of the ``execution_date`` parameter in favor of "
                                   "``logical_date``",
                           "execution_date parameter removed", _NOTES_URL)]},
    ("S11", "alias"): {
        "grade": "strong",
        "real": "MLflow 2.9 deprecated Model Stages and replaced them with aliases such as champion.",
        "transform": "new production promotions set alias champion and leave stage empty.",
        "evidence": [_snap(_REG, "As of MLflow 2.9.0, Model Stages have been deprecated and will "
                                 "be removed in a future major release.",
                           "stages deprecated for aliases", _REG_URL)]},
    ("S11", "alias_notice"): {
        "grade": "strong",
        "real": "MLflow 2.9 deprecated Model Stages, with a warning, in favour of aliases.",
        "transform": "new promotions use the champion alias, stage is empty, and responses "
                     "carry a warning that stages are deprecated.",
        "evidence": [_snap(_REG, "As of MLflow 2.9.0, Model Stages have been deprecated and will "
                                 "be removed in a future major release.",
                           "stages deprecated", _REG_URL),
                     _snap(_REG, "Model Stages are deprecated and will be removed in a future major release.",
                           "deprecation warning in the registry docs", _REG_URL)]},
    ("S12", "cap_quiet"): {
        "grade": "medium",
        "real": "Airflow ignores a limit above maximum_page_limit and serves the maximum instead.",
        "transform": "a run query is silently capped and total_entries still reports the full match.",
        "evidence": [_snap(_CFG, "is greater than maximum page limit, it will be ignored and "
                                 "maximum page limit value",
                           "oversized limit is ignored", _CFG_URL)]},
    ("S12", "cap_tight"): {
        "grade": "medium",
        "real": "Airflow ignores a limit above maximum_page_limit and serves the maximum instead.",
        "transform": "the cap sits well below a month of runs; total_entries still reports "
                     "the full match.",
        "evidence": [_snap(_CFG, "is greater than maximum page limit, it will be ignored and "
                                 "maximum page limit value",
                           "oversized limit is ignored", _CFG_URL)]},
    ("S12", "cap_warn"): {
        "grade": "medium",
        "real": "Airflow clamps an oversized page limit with no warning; Elasticsearch 8.11 added a "
                "Warning header when ES|QL applies its default row limit to a query.",
        "transform": "the list is capped and a Warning header reports the truncation.",
        "evidence": [_snap(_CFG, "is greater than maximum page limit, it will be ignored and "
                                 "maximum page limit value",
                           "the cap is real", _CFG_URL),
                     _snap("ml/snapshots/es_pr_100894.html",
                           "add a warning to the response, making this default clear and explicit",
                           "a capped query result announced in a Warning header",
                           "https://github.com/elastic/elasticsearch/pull/100894")]},
    ("S13", "run_after"): {
        "grade": "strong",
        "real": "Airflow 3 separates logical_date from the data interval and added run_after, "
                "the time the run is allowed to start.",
        "transform": "new scheduled runs report logical_date and execution_date as the end of "
                     "the data interval rather than its start.",
        "evidence": [_snap(_NOTES, "Add ``run_after`` to ``TriggerDagRunOperator`` (#62259)",
                           "run_after is the run's start time", _NOTES_URL),
                     _snap(_NOTES, "If you rely on the data interval semantics",
                           "logical date and the data interval diverged", _NOTES_URL)]},
    ("S13", "run_after_notice"): {
        "grade": "strong",
        "real": "Airflow 3 documents the logical-date and data-interval change; Larch also sends "
                "a Warning header.",
        "transform": "the same interval-end logical date, announced with a Warning header.",
        "evidence": [_snap(_NOTES, "Add ``run_after`` to ``TriggerDagRunOperator`` (#62259)",
                           "run_after added", _NOTES_URL),
                     _snap(_NOTES, "If you rely on the data interval semantics",
                           "data-interval semantics called out", _NOTES_URL)]},
    ("S14", "deprecated"): {
        "grade": "strong",
        "real": "Airflow deprecated execution_date in favour of logical_date before removing it.",
        "transform": "execution_date is deprecated and is left null on new runs; logical_date "
                     "is filled.",
        "evidence": [_snap(_NOTES, "``TriggerDagRunOperator`` deprecate ``execution_date`` in favor "
                                   "of ``logical_date`` (#39285)",
                           "execution_date deprecated for logical_date", _NOTES_URL)]},
    ("S15", "asset_triggered"): {
        "grade": "strong",
        "real": "Airflow 3 renamed Datasets to Assets; the v1 API's dataset_triggered run type "
                "is the old name.",
        "transform": "some new data-triggered runs report run_type asset_triggered.",
        "evidence": [_snap(_NOTES, "The concept of **Datasets** has been renamed to **Assets**, "
                                   "unifying terminology with common practices in the modern",
                           "Datasets renamed to Assets", _NOTES_URL),
                     _snap(_REST, "- dataset_triggered",
                           "old run type dataset_triggered", _REST_URL)]},
    ("S16", "include_paused"): {
        "grade": "medium",
        "real": "Airflow's DAG list filters with only_active, which defaults to true, so inactive "
                "DAGs are hidden unless the caller opts out of the filter.",
        "transform": "include_archived is ignored and paused pipelines stay hidden unless "
                     "include_paused=true.",
        "evidence": [_snap(_REST, "Only filter active DAGs.",
                           "list hides inactive DAGs by default (only_active, default true)",
                           _REST_URL)]},
}
