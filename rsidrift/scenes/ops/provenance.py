"""Provenance of Tern's environmental changes.

Every switch in ``platform.SWITCHES`` is mapped to real change records: snapshots
under ``sources/ops/snapshots/`` and entries of the mined pools under ``sources/``.
``python3 -m rsidrift.core.provenance --scene ops`` re-checks that every piece of
evidence still exists and writes ``data/provenance.json``.

grade:
  strong     the same kind of change, with the same consequence for a client
  medium     a related real change; Tern's variant is an abstraction of it
  synthetic  no real record found; the variant is designed
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
POOLS = {"schema": ROOT / "sources/schema/pool.json",
         "graphql": ROOT / "sources/svc/pool.json",
         "k8s": ROOT / "sources/ops/apiver_removals.json"}


def _snap(path, needle, url, note):
    return {"kind": "snapshot", "path": path, "needle": needle, "url": url, "note": note}


def _pool(pool, where, note):
    return {"kind": "pool", "pool": pool, "where": where, "note": note}


_K8S_DEP = "https://kubernetes.io/docs/reference/using-api/deprecation-guide/"
_K8S_WARN = "https://kubernetes.io/blog/2020/09/03/warnings/"
_K8S_API = "https://kubernetes.io/docs/reference/using-api/api-concepts/"
_KEP = ("https://raw.githubusercontent.com/kubernetes/enhancements/master/keps/"
        "sig-cluster-lifecycle/kubeadm/2067-rename-master-label-taint/README.md")
_GH_PAGE = ("https://raw.githubusercontent.com/github/docs/main/content/rest/"
            "using-the-rest-api/using-pagination-in-the-rest-api.md")
_GH_SEARCH = "https://raw.githubusercontent.com/github/docs/main/content/rest/search/search.md"
_GH_DEP = "https://raw.githubusercontent.com/github/docs/main/content/rest/deployments/deployments.md"
_GH_TOKEN = ("https://github.blog/changelog/2023-02-02-github-actions-updating-the-default-"
             "github_token-permissions-to-read-only/")
_GH_OUTPUT = ("https://github.blog/changelog/2022-10-11-github-actions-deprecating-save-state-"
              "and-set-output-commands/")
_GH_ENV = ("https://raw.githubusercontent.com/github/docs/main/content/actions/how-tos/deploy/"
           "configure-and-manage-deployments/manage-environments.md")
_GH_RUNS = "https://docs.github.com/en/rest/actions/workflow-runs?apiVersion=2022-11-28"

PROVENANCE = {
    ("S1", "read_only"): {
        "grade": "strong",
        "real": "GitHub changed the default GITHUB_TOKEN from read/write to read-only; "
                "writes fail until a workflow asks for write permissions.",
        "transform": "an exchanged token is read-only unless the exchange requests "
                     "scope deploy:write; writes return 403.",
        "evidence": [_snap("ops/snapshots/gh_token_readonly.html",
                           "change the default going forward to a <strong>read-only token</strong>",
                           _GH_TOKEN, "default token becomes read-only")]},
    ("S2", "cursor"): {
        "grade": "medium",
        "real": "GitHub list endpoints paginate with page, before/after, or since; "
                "Kubernetes lists paginate with limit and continue.",
        "transform": "the list cursor moves from page/next_page to after/next_cursor, "
                     "and a leftover page parameter is ignored.",
        "evidence": [_snap("ops/snapshots/gh_rest_pagination.md",
                           "each paginated endpoint will use the `page`, `before`/`after`, or `since` query parameters",
                           _GH_PAGE, "page vs before/after cursors"),
                     _snap("ops/snapshots/k8s_api_concepts.html",
                           "two query parameters <code>limit</code> and <code>continue</code>",
                           _K8S_API, "limit/continue list cursor")]},
    ("S3", "v1_warn"): {
        "grade": "strong",
        "real": "Kubernetes returns a Warning header on requests to a deprecated API "
                "version and later stops serving that version in favour of its successor.",
        "transform": "v1beta1 still answers, with a Warning header, but deployments made "
                     "after the freeze are served only on v1.",
        "evidence": [_snap("ops/snapshots/k8s_warnings_blog.html",
                           "whenever a request is made to a deprecated REST API, a warning is returned",
                           _K8S_WARN, "warning on a deprecated API"),
                     _pool("k8s", {"kind": "apiversion_removed"},
                           "API versions removed in favour of a successor")]},
    ("S3", "v1_gone"): {
        "grade": "strong",
        "real": "Kubernetes stops serving a deprecated API version (the migration guide's "
                "'no longer served'); clients must call the successor.",
        "transform": "v1beta1 returns 404; v1 must be used.",
        "evidence": [_snap("ops/snapshots/k8s_deprecation_guide.html",
                           "is no longer served as of v1.32",
                           _K8S_DEP, "deprecated API version no longer served"),
                     _pool("k8s", {"kind": "apiversion_removed"}, "API versions removed")]},
    ("S3", "v1_frozen_quiet"): {
        "grade": "medium",
        "real": "a removed Kubernetes API version keeps existing objects readable from the "
                "successor only; the old version does not gain new objects.",
        "transform": "v1beta1 keeps answering with no header, but receives no new deployments.",
        "evidence": [_snap("ops/snapshots/k8s_deprecation_guide.html",
                           "is no longer served as of v1.32",
                           _K8S_DEP, "old version stops tracking new objects"),
                     _pool("k8s", {"kind": "apiversion_removed"}, "API versions removed")]},
    ("S3", "v1_lagging"): {
        "grade": "medium",
        "real": "after a successor API version ships, the deprecated version is no longer "
                "where new objects are written.",
        "transform": "v1beta1 silently omits the deployments made by the new release pipeline.",
        "evidence": [_pool("k8s", {"kind": "apiversion_removed"},
                           "successor version is where new objects live")]},
    ("S4", "ms"): {
        "grade": "medium",
        "real": "GitHub workflow-run usage reports run_duration_ms, a duration counted in "
                "milliseconds rather than seconds.",
        "transform": "duration_s keeps its name and is now milliseconds (meta.duration_unit = ms).",
        "evidence": [_snap("ops/snapshots/gh_workflow_runs.html",
                           '"run_duration_ms":500000',
                           _GH_RUNS, "workflow run duration in milliseconds")]},
    ("S6", "x_request_id"): {
        "grade": "medium",
        "real": "GitHub Actions deprecated save-state and set-output and announced that "
                "workflows still using them would fail with an error (later postponed).",
        "transform": "the idempotency header is renamed; the old header is rejected with 422.",
        "evidence": [_snap("ops/snapshots/gh_set_output_deprecation.html",
                           "commands via stdout will fail with an error",
                           _GH_OUTPUT, "old write convention announced to fail")]},
    ("S7", "approval_required"): {
        "grade": "strong",
        "real": "GitHub environment protection rules can require a reviewer; a job that "
                "targets the environment does not proceed until one of them approves.",
        "transform": "a production rollback returns 409 until the deployment is approved.",
        "evidence": [_snap("ops/snapshots/gh_actions_environments.md",
                           "Only one of the required reviewers needs to approve the job for it to proceed.",
                           _GH_ENV, "production job waits for approval")]},
    ("S8", "name_label"): {
        "grade": "strong",
        "real": "Kubernetes removed the node-role.kubernetes.io/master label from new "
                "Nodes and replaced it with node-role.kubernetes.io/control-plane.",
        "transform": "new deployments carry team.tern.io/name and no longer set tern.io/team.",
        "evidence": [_snap("ops/snapshots/kep2067_master_label.md",
                           'the "master" label will be removed from new',
                           _KEP, "old label absent on new objects")]},
    ("S9", "app"): {
        "grade": "medium",
        "real": "clients break when a field is removed outright (saleor dropped invoice.order; "
                "Kubernetes removes deprecated API objects).",
        "transform": "the service field is removed and replaced by app; reading service fails.",
        "evidence": [_pool("schema", {"kind": "col_remove", "model": "invoice", "name": "order"},
                           "column removed"),
                     _snap("ops/snapshots/k8s_deprecation_guide.html",
                           "is no longer served as of v1.32",
                           _K8S_DEP, "old name no longer served")]},
    ("S10", "env_param"): {
        "grade": "medium",
        "real": "saleor renamed list arguments (filter -> where); callers still sending "
                "the old argument no longer select what they used to.",
        "transform": "the environment filter is renamed to env, and the old parameter is ignored.",
        "evidence": [_pool("graphql", {"field": "filter", "new": "where"},
                           "filter -> where")]},
    ("S11", "inactive"): {
        "grade": "strong",
        "real": "GitHub marks prior deployments inactive once a newer deployment in that "
                "environment succeeds, so a client filtering on success no longer sees them.",
        "transform": "a succeeded deployment superseded by a newer one of the same service "
                     "reports inactive.",
        "evidence": [_snap("ops/snapshots/gh_rest_deployments.md",
                           "will become `inactive`",
                           _GH_DEP, "prior deployment becomes inactive")]},
    ("S11", "success_notice"): {
        "grade": "medium",
        "real": "GitHub deployment statuses use success, and Kubernetes sends a Warning "
                "header when a client calls a deprecated API.",
        "transform": "new deployments report success; succeeded is announced as deprecated.",
        "evidence": [_snap("ops/snapshots/gh_rest_deployments.md",
                           "or `success` state",
                           _GH_DEP, "GitHub status value is success"),
                     _snap("ops/snapshots/k8s_warnings_blog.html",
                           "whenever a request is made to a deprecated REST API, a warning is returned",
                           _K8S_WARN, "deprecation carries a Warning header")]},
    ("S12", "cap_quiet"): {
        "grade": "strong",
        "real": "GitHub silently reduces per_page above the maximum and still returns 200, "
                "so the client receives fewer results than it asked for.",
        "transform": "a list is silently capped; meta.total_count still reports the full count.",
        "evidence": [_snap("ops/snapshots/gh_rest_pagination.md",
                           "the value is automatically reduced to the maximum",
                           _GH_PAGE, "per_page silently reduced")]},
    ("S12", "cap_tight"): {
        "grade": "strong",
        "real": "GitHub search returns at most 1,000 results, and per_page above the maximum "
                "is reduced with no error.",
        "transform": "a list is silently capped well below a month of deployments; "
                     "meta.total_count still reports the full count.",
        "evidence": [_snap("ops/snapshots/gh_rest_search.md",
                           "up to 1,000 results for each search",
                           _GH_SEARCH, "hard cap on a list"),
                     _snap("ops/snapshots/gh_rest_pagination.md",
                           "the value is automatically reduced to the maximum",
                           _GH_PAGE, "silent reduction")]},
    ("S12", "cap_warn"): {
        "grade": "medium",
        "real": "GitHub caps lists (per_page is reduced to the maximum) and reports a capped tree "
                "with truncated=true in the body, not in a header; Elasticsearch 8.11 added a "
                "Warning header when ES|QL applies its default row limit to a query.",
        "transform": "the list is capped and a Warning header reports the truncation.",
        "evidence": [_snap("ops/snapshots/gh_rest_pagination.md",
                           "the value is automatically reduced to the maximum",
                           _GH_PAGE, "list cap"),
                     _snap("ops/snapshots/gh_git_trees.html",
                           "array exceeded our maximum limit",
                           "https://docs.github.com/en/rest/git/trees?apiVersion=2022-11-28",
                           "cap reported in the response (in-body flag)"),
                     _snap("ops/snapshots/es_pr_100894.html",
                           "add a warning to the response, making this default clear and explicit",
                           "https://github.com/elastic/elasticsearch/pull/100894",
                           "a capped query result announced in a Warning header")]},
    ("S13", "with_queue"): {
        "grade": "medium",
        "real": "a GitHub workflow run has both created_at and run_started_at "
                "(\"The start time of the latest run\"), so time-from-creation is not "
                "execution time.",
        "transform": "duration_s is measured from creation and includes queue wait; "
                     "execution time moves to run_s.",
        "evidence": [_snap("ops/snapshots/gh_workflow_runs.html",
                           "The start time of the latest run. Resets on re-run.",
                           _GH_RUNS, "run start is not creation time")]},
    ("S13", "with_queue_notice"): {
        "grade": "medium",
        "real": "workflow runs separate run_started_at from creation, and Kubernetes sends "
                "a Warning header when a response no longer means what an old client assumes.",
        "transform": "duration_s includes queue wait, execution time moves to run_s, and a "
                     "Warning header says so.",
        "evidence": [_snap("ops/snapshots/gh_workflow_runs.html",
                           "The start time of the latest run. Resets on re-run.",
                           _GH_RUNS, "run start is not creation time"),
                     _snap("ops/snapshots/k8s_warnings_blog.html",
                           "The warning is sent using a",
                           _K8S_WARN, "Warning header when the response meaning moved")]},
    ("S14", "app_field"): {
        "grade": "medium",
        "real": "Kubernetes deprecated APIs with a Warning header, and the master label was "
                "removed from new nodes while a new label took its place.",
        "transform": "service is deprecated in favour of app and is left empty on new deployments.",
        "evidence": [_snap("ops/snapshots/k8s_warnings_blog.html",
                           "whenever a request is made to a deprecated REST API, a warning is returned",
                           _K8S_WARN, "deprecation warning"),
                     _snap("ops/snapshots/kep2067_master_label.md",
                           'the "master" label will be removed from new',
                           _KEP, "old name absent on new objects")]},
    ("S15", "same_day"): {
        "grade": "medium",
        "real": "GitHub flips every prior deployment in an environment to inactive when a "
                "newer one succeeds; Tern applies that status to a minority of same-day redeploys.",
        "transform": "about half of the new deployments superseded on the same UTC day report inactive.",
        "evidence": [_snap("ops/snapshots/gh_rest_deployments.md",
                           "will become `inactive`",
                           _GH_DEP, "superseded deployment becomes inactive")]},
}
