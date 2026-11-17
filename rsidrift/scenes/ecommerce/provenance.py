"""Provenance of Kestrel's environmental changes.

Every switch in ``platform.SWITCHES`` is mapped to real change records: files in the
upstream saleor clone (pinned commit), snapshots under ``sources/ecommerce/snapshots/``
and entries of the mined pools under ``sources/``. ``python3 -m rsidrift.core.provenance --scene ecommerce`` re-checks that
every piece of evidence still exists and writes ``data/provenance.json``.

grade:
  strong     the same kind of change, with the same consequence for a client
  medium     a related real change; Kestrel's variant is an abstraction of it
  synthetic  no real record found; the variant is designed
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
UPSTREAMS = {"saleor": {"repo": "saleor/saleor", "path": ROOT / "sources/upstream/saleor__saleor"}}
POOLS = {"schema": ROOT / "sources/schema/pool.json",
         "graphql": ROOT / "sources/svc/pool.json",
         "k8s": ROOT / "sources/ops/apiver_removals.json"}


def _file(path, needle, note):
    return {"kind": "file", "upstream": "saleor", "path": path, "needle": needle, "note": note}


def _pool(pool, where, note):
    return {"kind": "pool", "pool": pool, "where": where, "note": note}


def _snap(path, needle, url, note):
    return {"kind": "snapshot", "path": path, "needle": needle, "url": url, "note": note}


_ES_LIMIT_PR = "https://github.com/elastic/elasticsearch/pull/100894"


PROVENANCE = {
    ("S1", "short_ttl"): {
        "grade": "medium",
        "real": "saleor access tokens are short-lived JWTs (default 5 minutes) paired "
                "with refresh tokens; legacy token fields were replaced.",
        "transform": "token lifetime shortened to a few calls; stale clients that "
                     "authenticate once per run start getting 401s.",
        "evidence": [_file("saleor/settings.py", 'JWT_TTL_ACCESS", "5 minutes"',
                           "access-token TTL setting"),
                     _pool("graphql", {"type": "Query", "field": "token", "kind": "rename"},
                           "Query.token deprecated")]},
    ("S2", "cursor_param"): {
        "grade": "medium",
        "real": "no pagination migration in the saleor records; elsewhere, Shopify's 2019-07 REST "
                "API replaced the page parameter with a page_info cursor (old clients 'stop "
                "working past the first page') and Elasticsearch 7.0 moved scroll_id out of the "
                "URL into the request body; Cosmos DB carries its page token in a request "
                "header. Same mechanism (the paging convention changes under old clients), "
                "different form: no record moves a token from a header to a query parameter.",
        "transform": "page token moves from a request header to a query parameter.",
        "evidence": [_snap("ecommerce/snapshots/shopify_relative_pagination.html",
                           "stop working past the first page",
                           "https://www.shopify.com/partners/blog/relative-pagination",
                           "paging convention replaced; old clients fail past page 1"),
                     _snap("ecommerce/snapshots/es_scroll_api_7_17.html",
                           "We recommend only specifying scroll IDs using",
                           "https://www.elastic.co/guide/en/elasticsearch/reference/7.17/"
                           "scroll-api.html",
                           "page token moved to another request location (7.0)"),
                     _snap("ecommerce/snapshots/cosmos_request_headers.html",
                           "resubmitting the request with the x-ms-continuation request header "
                           "set to this value",
                           "https://learn.microsoft.com/en-us/rest/api/cosmos-db/"
                           "common-cosmosdb-rest-request-headers",
                           "page token carried in a request header (the old convention)")]},
    ("S3", "v1_frozen"): {
        "grade": "strong",
        "real": "saleor deprecated its legacy Payments API in favour of the "
                "Transactions API; old fields keep working but new payment data "
                "flows through transactions.",
        "transform": "API v1 keeps answering (with a Deprecation header) but receives "
                     "no new orders; v2 is the successor.",
        "evidence": [_pool("graphql", {"reason~": "legacy Payments API is deprecated"},
                           "fields deprecated for the Transactions API"),
                     _pool("k8s", {}, "Kubernetes API versions removed in favour of "
                                      "successors")]},
    ("S3", "v1_gone"): {
        "grade": "strong",
        "real": "Kubernetes removed deprecated API versions (e.g. extensions/v1beta1 -> "
                "apps/v1); saleor removed deprecated fields.",
        "transform": "API v1 returns 404; v2 must be used.",
        "evidence": [_pool("k8s", {}, "API versions removed"),
                     _pool("graphql", {"kind": "remove"}, "GraphQL fields removed")]},
    ("S4", "li"): {
        "grade": "strong",
        "real": "saleor migration 0089 (2020-09-02) changed order money fields from 2 "
                "to 3 decimal places; DEFAULT_DECIMAL_PLACES = 3.",
        "transform": "amounts switch from fen (exp 2) to li (exp 3); meta.minor_unit_exp "
                     "changes accordingly.",
        "evidence": [_file("saleor/order/migrations/0089_auto_20200902_1249.py",
                           "decimal_places=3", "order money fields to 3 decimals"),
                     _file("saleor/settings.py", "DEFAULT_DECIMAL_PLACES = 3",
                           "global money precision")]},
    ("S5", "utc8"): {
        "grade": "synthetic",
        "real": "saleor records only rename time fields (created -> created_at); no "
                "timezone switch.",
        "transform": "platform timestamps and date filters move from UTC to UTC+8.",
        "evidence": []},
    ("S6", "x_idem_key"): {
        "grade": "medium",
        "real": "saleor removed webhook secretKey: payloads are signed with JWS "
                "instead, so clients must verify a different header.",
        "transform": "the idempotency header is renamed.",
        "evidence": [_pool("graphql", {"field": "secretKey", "kind": "remove"},
                           "webhook secretKey removed (JWS signing)")]},
    ("S7", "reconcile_required"): {
        "grade": "medium",
        "real": "with the Transactions API, saleor refunds go through transaction "
                "actions instead of the legacy OrderAction.REFUND.",
        "transform": "refunds require a new preceding step (reconcile).",
        "evidence": [_pool("graphql", {"type": "OrderAction", "field": "REFUND"},
                           "OrderAction.REFUND deprecated")]},
    ("S8", "orderline"): {
        "grade": "strong",
        "real": "saleor renamed the model OrderedItem to OrderLine.",
        "transform": "a warehouse table is renamed; the old name survives as a "
                     "compatibility view that is no longer maintained.",
        "evidence": [_pool("schema", {"kind": "table_rename", "old": "OrderedItem",
                                      "new": "OrderLine"}, "OrderedItem -> OrderLine")]},
    ("S10", "archived_include"): {
        "grade": "strong",
        "real": "saleor renamed query arguments (filter -> where, query -> search) "
                "across many list queries.",
        "transform": "the list parameter controlling archived orders is renamed; the "
                     "old parameter is ignored (meta.archived_hidden > 0).",
        "evidence": [_pool("graphql", {"field": "filter", "new": "where"},
                           "filter -> where"),
                     _pool("graphql", {"field": "query", "new": "search"},
                           "query -> search")]},
    ("S11", "completed_new"): {
        "grade": "strong",
        "real": "saleor migration 0092 (2020-11-23) added the order status "
                "'unconfirmed'; later migrations added further statuses.",
        "transform": "newly settled orders report a new status value; legacy orders "
                     "keep the old one.",
        "evidence": [_file("saleor/order/migrations/0092_order_unconfirmed.py",
                           '("unconfirmed", "Unconfirmed")', "new order status value")]},
    ("S12", "cap"): {
        "grade": "strong",
        "real": "saleor caps list queries at GRAPHQL_PAGINATION_LIMIT = 100 (enforced by "
                "an assert, i.e. loud) and records a newly introduced per-call limit "
                "(bulk delete, default 100); product attribute lists are silently cut "
                "to a default limit of 100 with no error.",
        "transform": "list results are capped (meta.truncated); clients must narrow "
                     "queries with since/until.",
        "evidence": [_file("saleor/settings.py", "GRAPHQL_PAGINATION_LIMIT = 100",
                           "list size cap"),
                     _file("saleor/graphql/core/connection.py",
                           "exceeds the `first` limit of", "cap enforced (assert)"),
                     _file("saleor/graphql/schema.graphql",
                           "Maximum number of attributes to return. Default is 100.",
                           "silent default cap on a list"),
                     _file("CHANGELOG.md", "BULK_DELETE_LIMIT", "limit introduced")]},
    ("S13", "gross"): {
        "grade": "strong",
        "real": "saleor split order totals into net and gross (migration 0015 adds "
                "total_net; 0037 renames shipping_price -> shipping_price_gross) and "
                "renamed totalCaptured -> totalCharged.",
        "transform": "the amount field starts to include shipping; the goods amount "
                     "moves to a new field.",
        "evidence": [_file("saleor/order/migrations/0015_auto_20170206_0407.py",
                           'name="total_net"', "total_net introduced"),
                     _file("saleor/order/migrations/0037_auto_20180228_0450.py",
                           'new_name="shipping_price_gross"', "shipping price -> gross"),
                     _pool("graphql", {"type": "Order", "field": "totalCaptured"},
                           "totalCaptured -> totalCharged")]},
    ("S13", "gross_notice"): {
        "grade": "strong",
        "real": "saleor kept boolean price-display / tax fields whose meaning moved "
                "elsewhere and marked them deprecated with an explanation "
                "(displayGrossPrices, chargeTaxes).",
        "transform": "the amount field starts to include shipping and responses carry a "
                     "Warning header explaining it.",
        "evidence": [_file("saleor/graphql/schema.graphql",
                           "to determine whether to display gross or net prices",
                           "displayGrossPrices deprecated, meaning moved"),
                     _file("saleor/graphql/product/types/products.py",
                           'deprecation_reason="Always returns `null`."',
                           "deprecated field keeps its name, value no longer meaningful")]},
    ("S9", "buyer_id"): {
        "grade": "strong",
        "real": "saleor removed deprecated inputs and columns outright (checkoutId "
                "argument removed; invoice.order column removed), so old callers error.",
        "transform": "an order field is removed and replaced by a new name; reading the "
                     "old field fails.",
        "evidence": [_file("CHANGELOG.md", "Removed the deprecated `checkoutId` input argument",
                           "argument removed"),
                     _pool("schema", {"kind": "col_remove", "model": "invoice", "name": "order"},
                           "column removed")]},
    ("S14", "sales_channel"): {
        "grade": "strong",
        "real": "saleor deprecated fields in favour of successors while still serving them "
                "(Product.variants -> productVariants); the deprecated Order.payments "
                "only reflects legacy data once the Transactions API is used.",
        "transform": "an order field is deprecated in favour of a new one and is no longer "
                     "filled for new orders.",
        "evidence": [_file("saleor/graphql/schema.graphql",
                           'variants: [ProductVariant!] @deprecated(reason: "Use `productVariants`',
                           "field deprecated for a successor"),
                     _file("saleor/graphql/schema.graphql",
                           'payments: [Payment!]! @deprecated(reason: "The legacy Payments API',
                           "deprecated field only has legacy data")]},
    ("S11", "completed_notice"): {
        "grade": "strong",
        "real": "saleor deprecated enum values in favour of new ones "
                "(OrderSortField.FULFILLMENT_STATUS -> STATUS, CREATION_DATE -> CREATED_AT).",
        "transform": "new orders report a new status value; the old value is announced as "
                     "deprecated in a response header.",
        "evidence": [_file("saleor/graphql/schema.graphql",
                           'FULFILLMENT_STATUS @deprecated(reason: "Use `STATUS` instead.")',
                           "enum value deprecated"),
                     _file("saleor/graphql/schema.graphql",
                           'CREATION_DATE @deprecated(reason: "Use `CREATED_AT` instead.")',
                           "enum value deprecated")]},
    ("S15", "settled_offline"): {
        "grade": "strong",
        "real": "saleor added minority order statuses without any notice (migration 0092 "
                "unconfirmed, 0097 returned / partially_returned, 0164 expired).",
        "transform": "a minority of newly settled orders report a new status value.",
        "evidence": [_file("saleor/order/migrations/0092_order_unconfirmed.py",
                           '("unconfirmed", "Unconfirmed")', "status added"),
                     _file("saleor/order/migrations/0164_auto_20230329_1200.py",
                           '("expired", "Expired")', "status added")]},
    ("S12", "cap_warn"): {
        "grade": "medium",
        "real": "saleor caps list size (GRAPHQL_PAGINATION_LIMIT = 100) but no saleor cap warns; "
                "Elasticsearch 8.11 added a Warning header when ES|QL applies its default row "
                "limit to a query, keeping the capped result.",
        "transform": "list results are capped and a Warning header reports the truncation.",
        "evidence": [_file("saleor/settings.py", "GRAPHQL_PAGINATION_LIMIT = 100",
                           "list size cap"),
                     _snap("ecommerce/snapshots/es_pr_100894.html",
                           "add a warning to the response, making this default clear and explicit",
                           _ES_LIMIT_PR, "a capped query result announced in a Warning header")]},
    ("S12", "cap_quiet"): {
        "grade": "medium",
        "real": "saleor cuts some lists to a default limit without any error "
                "(assignedAttributes default 100; event messages truncated to 512 chars).",
        "transform": "list results are silently capped; meta.total_count still reports "
                     "the full count.",
        "evidence": [_file("saleor/graphql/schema.graphql",
                           "Maximum number of attributes to return. Default is 100.",
                           "silent default cap"),
                     _file("saleor/graphql/schema.graphql",
                           "The maximum length is 512 characters; any text exceeding this "
                           "limit will be truncated.", "silent truncation")]},
    ("S12", "cap_tight"): {
        "grade": "medium",
        "real": "saleor cuts some lists to a default limit without any error "
                "(assignedAttributes default 100); far above the limit the loss is large.",
        "transform": "list results are silently capped well below a month of orders; "
                     "meta.total_count still reports the full count.",
        "evidence": [_file("saleor/graphql/schema.graphql",
                           "Maximum number of attributes to return. Default is 100.",
                           "silent default cap")]},
    ("S3", "v1_frozen_quiet"): {
        "grade": "strong",
        "real": "saleor's non-deprecated totalAuthorized ignores legacy payments as soon as "
                "a transaction exists, i.e. an old path silently stops reflecting new data.",
        "transform": "API v1 keeps answering without any header but receives no new orders.",
        "evidence": [_file("saleor/graphql/order/types.py",
                           "def _resolve_total_get_total_authorized(data):",
                           "old path silently stale after successor")]},
    ("S3", "v1_lagging"): {
        "grade": "medium",
        "real": "saleor kept non-deprecated fields that silently show only part of the data "
                "after a successor appeared (Voucher.code returns one of several codes; "
                "unitDiscount omits order-level discounts).",
        "transform": "API v1 silently omits the orders placed through a new checkout flow.",
        "evidence": [_file("saleor/graphql/discount/dataloaders.py",
                           "voucher_codes_map[voucher_code.voucher_id] = voucher_code.code",
                           "one code kept, others hidden"),
                     _file("saleor/graphql/schema.graphql",
                           "Order-level discounts which affect the line are not visible",
                           "partial value, no deprecation")]},
}
