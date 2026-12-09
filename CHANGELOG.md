# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

## [1.7.0] - 2026-12-09

### Added

- **`include_subclasses` on an auto-index entry** (#67). Connects every
  concrete (multi-table) and proxy subclass of the configured model, and any
  subclass prepared after startup, so a model family indexes under one index.
  Django sends a subclass's own class as the signal sender, so before this a
  subclass's saves were silently not indexed.
- **`register_auto_index(name, model, **config)` and
  `unregister_auto_index(name)`** (#67). A package registers its own index
  from `AppConfig.ready()`; an `ICV_SEARCH_AUTO_INDEX` entry of the same name
  replaces it, and a value of `None` disables it.

### On upgrade

- Nothing changes for an existing configuration: `include_subclasses`
  defaults to `False`, and settings entries connect exactly as before.
  `ICV_SEARCH_AUTO_INDEX` now accepts `None` as an entry value (meaning
  "disable the package registration of this name").

## [1.6.2] - 2026-11-26

### Changed

- **The logging-handler boot check is now an Error: `icv_search.E006` replaces
  `icv_search.W001`** (ADR-101 decision 3, `docs/STANDARDS.md` section 15,
  umbrella icvoss/icv-oss-umbrella#678). ADR-101 and STANDARDS require this
  check to fail as `django.core.checks.Error`, not `Warning`; the previous
  release shipped it as a Warning in error. `manage.py check`,
  `check --deploy` and `runserver` now fail when no handler is reachable from
  the `icv_search` logger (a handler on the logger itself, or on an ancestor while
  `propagate` stays true; `logging.lastResort` does not count). The detection
  logic is unchanged. The retired `icv_search.W001` id is not reused.

### On upgrade

- **Behaviour change: `manage.py check` and `check --deploy` now error.** A
  project whose `LOGGING` configures no handler for `icv_search` or the root logger
  previously saw the Warning `icv_search.W001`; it now sees the Error
  `icv_search.E006` and the check run exits non-zero. Add a handler for `icv_search`
  (or the root logger) in `LOGGING`, e.g. `LOGGING["loggers"]["icv_search"] =
  {"handlers": [...], "level": "WARNING", "propagate": True}`. If you have
  silenced the old id in `SILENCED_SYSTEM_CHECKS`, replace `icv_search.W001` with
  `icv_search.E006`.

## [1.6.1] - 2026-11-26

### Added

- **`icv_search.W001` system check** (ADR-101 decision 3, umbrella
  icvoss/icv-oss-umbrella#678). Warns at `manage.py check`, `runserver` and
  deploy when no logging handler is reachable from the `icv_search` logger
  (a handler on the logger itself, or on an ancestor while `propagate` stays
  true; `logging.lastResort` does not count). Without one, the failures this
  package logs (index create/delete/settings-sync exceptions, document
  index/remove failures in auto-indexing, the query-logging exception) are
  invisible.

### Upgrade note

- **New warning on upgrade.** A project whose `LOGGING` configures no handler
  for `icv_search` or the root logger will now see `icv_search.W001` from
  `manage.py check`. It is a Warning, not an Error, so boot is unaffected;
  add a handler for `icv_search` (or the root logger) to clear it, or list it
  in `SILENCED_SYSTEM_CHECKS`. A project that runs
  `check --fail-level WARNING` will fail until one of those is done.

## [1.6.0] - 2026-09-18

### Fixed

- **ADR-101 operator visibility:** previously silent failure paths now emit
  WARNING or DEBUG logs as shipped. Return values and HTTP response bodies
  are unchanged; only observability changes.

- Log unresolvable `ICV_SEARCH_AUTO_INDEX` model paths instead of silently
  skipping SearchableMixin settings extraction (#42).
- Log per-ID `get_documents()` fetch failures instead of discarding them
  silently (#39).
- Log temp-index cleanup failures in `reindex_zero_downtime()` (swap fallback,
  post-swap success cleanup, and outer failure cleanup) (#54).
- Log `backend.health()` exceptions in the health check view while keeping the
  HTTP body unchanged (#40).
- Log numeric-to-string fallthrough in boost `_evaluate_operator`: DEBUG for
  `eq`/`neq`, WARNING for `gt`/`gte`/`lt`/`lte` (#52).

## [1.5.1] - 2026-09-15

### Fixed

- Auto-indexing now waits for the surrounding database transaction to commit.
  A rolled-back model save or delete no longer sends an index task or changes
  the search engine. When an auto-index `should_update` predicate changes from
  true to false, the package now removes the existing document rather than
  leaving it in search results.
- Search-result cache keys now include the resolved engine index identity. Two
  tenant indexes with the same logical name no longer share cached search or
  autocomplete results.

### Changed

- CI now runs `makemigrations icv_search --check --dry-run` with the package's
  real migration graph enabled, preventing model-state changes from shipping
  without a package migration.

## [1.5.0] - 2026-09-11

### Changed

- **ADR-052: model base resolved from settings, not a guarded icv-core import**
  (icvoss/django-icv-search#12). Models inherit
  `icv_search.conf.get_base_model()`
  (`ICV_SEARCH_BASE_MODEL` -> `ICV_BASE_MODEL` ->
  `icv_search._compat.BaseModel`). System check
  `icv_search.E005` rejects a non-abstract resolved base. The bundled
  `_compat.BaseModel` field kwargs already matched the committed migration
  state (`verbose_name` / `db_index`), so no migration was required.

  **For consumers:** if you previously relied on installing `django-icv-core`
  to auto-detect the shared base, set
  `ICV_BASE_MODEL = "icv_core.models.BaseModel"` once. Standalone installs
  need no change. The optional `[icv-core]` extra remains available to pull
  django-icv-core; it no longer changes the base by itself.

## [1.4.0] - 2026-09-05

### Fixed

- **Shipped the migration #31 forgot** (issue #36). The `help_text` on
  `SearchClick.tenant_id` and `SearchQueryLog.tenant_id` changed in 1.3.0
  without a migration, so any consumer running `makemigrations --check`
  with this package installed failed it, and plain `makemigrations`
  generated the package's migration into the consumer's own project.
  Migration `0007_tenant_id_help_text` carries the two `AlterField`
  operations; it is state-only (no schema change) and must be applied on
  upgrade. CI still has no gate that exercises the real migration graph;
  that half of #36 stays open.

### Changed

- **Adopted ADR-037's fleet-global settings for the user FK and cache
  routing** (issue #33). Two new settings are honoured, both falling back to
  existing behaviour when unset:

  - `ICV_AUTH_USER_MODEL` (falls back to `settings.AUTH_USER_MODEL`):
    `SearchQueryLog.user` now targets this resolved model instead of reading
    `settings.AUTH_USER_MODEL` directly. With the override unset, the FK
    still deconstructs to `settings.AUTH_USER_MODEL`, so shipped migrations
    stay byte-stable; no new migration is generated.
  - `ICV_CACHES_ALIAS` (falls back to `"default"`): the debounce buffers
    (`auto_index.py`, `tasks.py`) and the merchandising rule cache
    (`merchandising_cache.py`) now cache through this alias instead of
    Django's bare default-alias `cache` object.

  `ICV_SEARCH_CACHE_ALIAS` (the search result cache's own alias) is
  unchanged as a setting and is **not** renamed or deprecated: it stays
  package-scoped because the result cache is deliberately separately
  evictable from other icv caches (ADR-037 second amendment, ruling 2). Its
  default changes from the literal `"default"` to the resolved
  `ICV_CACHES_ALIAS`.

  **For consumers:** if you already set `ICV_SEARCH_CACHE_ALIAS` explicitly,
  nothing changes. If you set `ICV_CACHES_ALIAS` fleet-wide but left
  `ICV_SEARCH_CACHE_ALIAS` unset, search results now cache through
  `ICV_CACHES_ALIAS` instead of Django's `"default"` alias; if that alias
  does not exist in your `CACHES`, configure it or set
  `ICV_SEARCH_CACHE_ALIAS` explicitly. Debounce buffering and merchandising
  rule caching move the same way. If neither setting is set, behaviour is
  unchanged.

- **`tenant_id` on `SearchQueryLog` and `SearchClick` is now documented as
  advisory, not an isolation boundary** (#30). Its `help_text` previously read
  "Tenant identifier for multi-tenant setups", which reads as an assurance.
  It is a plain indexed string with no foreign key and no constraint; this
  package ships no custom manager, so nothing filters it by default. The
  service-layer analytics functions filter by it only when a caller passes a
  non-empty value and **fail open** when it is omitted, returning every
  tenant's rows.

  Documentation only: no field, migration or behaviour changes. The
  `help_text`, both model docstrings and the README's "Multi-Tenancy" section
  now state the limitation, and distinguish it from
  `ICV_SEARCH_TENANT_PREFIX_FUNC`, which prefixes **index names** and does
  isolate. The README also records that retention is time-based only, with no
  per-user or per-tenant erasure path.

  **For consumers:** nothing to change. If you relied on the previous wording
  to mean these rows were tenant-isolated, they were not, and you should
  enforce scoping in your own project.

### Added

- `tests/test_conf_adr037.py`, pinning `ICV_AUTH_USER_MODEL` and
  `ICV_CACHES_ALIAS` resolution, and `ICV_SEARCH_CACHE_ALIAS` chaining onto
  the resolved `ICV_CACHES_ALIAS`. Extended `tests/test_analytics.py`,
  `tests/test_debounce.py` and `tests/test_merchandising_cache.py` with
  driving tests that the FK and the three cache call sites actually honour
  the new settings, not just that `conf.py` resolves them.
- `tests/test_tenant_id_is_advisory.py`, pinning the documented behaviour so
  the docs cannot drift from the code: the absence of a custom manager, the
  absence of an FK or constraint, the fail-open filtering, and the presence of
  the caveat wording itself. If real scoping is added later these fail, which
  is the prompt to update the documentation in the same pass.

## [1.3.0] - 2026-08-19

### Added

- **Django 6.1 added to the CI test matrix** and declared via the
  `Framework :: Django :: 6.1` classifier.

### Changed

- **Behaviour changing:** the bundled fallback `BaseModel` (used when
  django-icv-core is not installed) no longer sets a default
  `Meta.ordering` (ADR-066). A `Meta.ordering` on a shared base defeats
  `values()`/`values_list()` combined with `distinct()` in every inheriting
  model. Every concrete model in this package already declares its own
  explicit `ordering`, so no model loses its current sort order and no
  compensating changes were needed.

### Fixed

- `icv_search_intelligence --all-indexes` built its index list with
  `SearchQueryAggregate.objects.values_list("index_name", flat=True).distinct()`.
  `SearchQueryAggregate.Meta.ordering = ["-date"]` made Django append `date`
  to the SELECT, so DISTINCT applied to `(index_name, date)` rather than
  `index_name` alone: an index with rows on several aggregate dates produced
  one list entry per date, and the whole intelligence pass (including the
  pg_trgm-backed `cluster_queries`/`suggest_synonyms` calls) re-ran once per
  date per index. The query now clears ordering with `.order_by()` before
  `.distinct()` so each index is reported exactly once.

## [1.2.3] - 2026-08-09

### Fixed

- `publish.yml` did not install `celery`, unlike `ci.yml`, so the six
  debounce tests failed on the tag-triggered run with
  `AttributeError: ... does not have the attribute 'apply_async'`: without
  celery, `@shared_task`'s no-op fallback returns a bare function. The
  1.2.2 tag was cut but never published as a result. The two workflows now
  install the same set.

## [1.2.2] - 2026-08-09

### Fixed

- **Security**: the click-tracking endpoint (`POST /api/icv-search/click/`)
  accepted a `tenant_id` field from client-supplied JSON and passed it
  through to `log_click()` unchecked. Since the endpoint is CSRF-exempt and
  publicly reachable, any caller could attribute a click event to an
  arbitrary tenant. Tenant attribution is now always derived server-side
  from `icv_search.middleware.get_current_tenant_id()` (populated by
  `ICVSearchTenantMiddleware`); a `tenant_id` in the request body, if
  present, is ignored (#9).
- `auto_index.py` dispatched one Celery task per document on bulk
  delete/save (`_handle_post_delete` had no debounce/coalescing at all,
  unlike the save path). A bulk delete firing per-row `post_delete`
  signals could flood the queue with one `remove_documents` task per row.
  The delete path now shares the same debounce buffering as the save
  path, via `ICV_SEARCH_DEBOUNCE_SECONDS` (#6).
- The debounce buffer (save and, since #6, delete) had no size cap and
  flushed the entire accumulated buffer in a single request. A high-rate
  save/delete loop (bulk backfill, reprocessing) could accumulate the
  whole operation in memory before flushing as one oversized request. The
  buffer now flushes early once it reaches
  `ICV_SEARCH_DEBOUNCE_MAX_BUFFER_SIZE` (default 500), and the flush
  itself is sent to the backend in chunks of
  `ICV_SEARCH_DEBOUNCE_FLUSH_CHUNK_SIZE` (default 500) rather than a
  single unbounded call (#7).
- `services.indexing.create_index()` raised `IndexNotFoundError` on the
  very first call for a given index name when using `PostgresBackend`
  with `ICV_SEARCH_AUTO_SYNC` on (the default) and Celery unavailable.
  `index.save()` fired the auto-sync `post_save` signal, which called
  `backend.update_settings()` synchronously, before `backend.create_index()`
  had actually provisioned the engine-side index; for `PostgresBackend`,
  `update_settings()` requires the index metadata row to already exist.
  `backend.create_index()` now runs before `index.save()`, so the engine
  index exists before anything tries to sync settings to it. A
  `create_index()` failure still results in a saved `SearchIndex` row and
  a "failed" `IndexSyncLog` entry, per BR-007 (#10).

### Added

- `ICV_SEARCH_DEBOUNCE_MAX_BUFFER_SIZE` setting (default `500`): triggers
  an early debounce flush once the buffer reaches this size, regardless
  of the remaining time window. Set to `0` to disable (time-only
  flushing, matching pre-#7 behaviour).
- `ICV_SEARCH_DEBOUNCE_FLUSH_CHUNK_SIZE` setting (default `500`): chunk
  size used when a debounce flush sends buffered documents/IDs to the
  backend. Set to `0` to disable chunking (a single request for the
  whole buffer, matching pre-#7 behaviour).

### Docs

- Documented that `/stats` `usedDatabaseSize / databaseSize` (Meilisearch)
  is an LMDB memory-map ratio, not a physical disk usage signal, and does
  not shrink after large deletes. See `get_index_stats` in the README (#8).

## [1.2.1] - 2026-07-12

### Fixed

- `SearchQuery.filter()` compiled to a Meilisearch-only filter expression
  list (`_build_filter_expression()`) regardless of the configured backend.
  `DummyBackend` raised `AttributeError` (its filter matcher calls
  `.items()` on the value) and `PostgresBackend` silently ignored the
  filter and returned unfiltered results (a list matched neither its
  dict nor its string branch). Only `MeilisearchBackend` tolerated the
  list because its HTTP API accepts either a filter string or an array
  of clause strings. `SearchQuery.filter()` now stores filters in the
  Django-native dict form that `search()` and every backend already
  translate at execute time, matching the documented filter contract.
  The `field__in=[...]` suffix is normalised to a bare list value (the
  convention backends expect) before being handed to the backend.

## [1.2.0] - 2026-07-09

### Added

- Squashed migration `0001_squashed_0006_alter_searchindex_settings_help_text` replacing 0001 to 0006. Existing
  databases that applied the original series are unaffected (Django
  no-ops through the `replaces` list); fresh installs apply the single
  squashed migration. The replaced originals remain in the package and
  will be removed in the next major release once all installations have
  passed the squash point.

### Changed

- Minimum Django is now 5.2 (was 5.0). Django 5.2 and 6.0 are the
  supported and CI-tested versions.
- Packaging: the build backend now requires setuptools 77+ (PEP 639
  SPDX licence metadata) and no longer lists wheel; project URLs point
  at the icvoss GitHub organisation.

## [1.1.3] - 2026-06-24

### Fixed

- `delete_documents_by_filter` is now substitutable across all backends.
  Previously `BaseSearchBackend.delete_documents_by_filter` raised
  `NotImplementedError`, so backends without a native filter-delete endpoint
  (PostgreSQL, Dummy) could not satisfy the documented interface: callers had
  to type-check the concrete backend. The base now provides a working default
  that searches by the filter and deletes the matching primary keys via
  `delete_documents`. Meilisearch keeps its native single-request override.
  The service no longer pre-translates dict filters to Meilisearch string
  syntax; the filter is passed through and each backend translates its own
  (so a Django-native dict filter works everywhere).

## [1.1.2] - 2026-06-20

### Fixed

- Index settings sync now normalises legacy snake_case keys (e.g.
  `ranking_rules`, `searchable_attributes`) and the bare `ranking` alias to the
  camelCase form Meilisearch expects (`rankingRules`, `searchableAttributes`).
  Previously these were forwarded verbatim, causing Meilisearch to reject the
  settings PATCH with a 400 `Unknown field` error and leaving the index
  unsynced. The `SearchIndex.settings` help text now documents the camelCase
  convention.

## [1.1.1] - 2026-04-20

### Added

- `clear_sync_logs(days_older_than=90)` service function to purge old
  `IndexSyncLog` entries beyond the retention period.
- `cleanup_sync_logs` Celery task for periodic log cleanup via beat.
- `icv_search_cleanup_sync_logs` management command with `--days` and
  `--dry-run` options.
- `ICV_SEARCH_SYNC_LOG_RETENTION_DAYS` setting (default 90) to control
  the retention period for sync logs.

## [1.0.0] - 2026-04-16

First stable release. Promotes 1.0.0b1 to GA with fixes and expanded test
coverage for cross-backend parameter handling.

### Fixed

- `multi_search()` now forwards all search params and normalises naming
  consistently with `search()`
- Non-Meilisearch backends emit warnings for unsupported params instead of
  silently dropping them; docstrings updated to reflect backend capabilities
- `SearchableMixin` UUID default assertion relaxed to accept `_make_uuid`

### Added

- Cross-backend tests covering param forwarding and field restriction
- Tests for unsupported-param warnings on non-Meilisearch backends
- 90% coverage threshold

### Changed

- README documents all 1.0.0b1 features
- Classifier bumped to `Development Status :: 5 - Production/Stable`

## [1.0.0b1] - 2026-04-07

First beta towards 1.0: full Meilisearch capability parity.

### Added

- Full Meilisearch capability coverage: hybrid/semantic search, cropping,
  page-based pagination, geo bounding box/polygon, and 20+ new search params
- **Search parameters**: `attributes_to_retrieve`, `attributes_to_search_on`,
  `crop_fields`/`crop_length`/`crop_marker`, `show_ranking_score_details`,
  `show_matches_position`, `ranking_score_threshold`, `distinct` (query-time),
  `hybrid`/`vector`/`retrieve_vectors` (semantic search), `page`/`hits_per_page`,
  `locales`, `geo_bbox`, `geo_polygon`
- **Index settings services** (30+ functions): `displayedAttributes`,
  `distinctAttribute`, `pagination.maxTotalHits`, `faceting` (sortFacetValuesBy,
  maxValuesPerFacet), `proximityPrecision`, `searchCutoffMs`, `dictionary`,
  `separatorTokens`/`nonSeparatorTokens`, `prefixSearch`, `embedders`,
  `localizedAttributes`, `rankingRules`, each with get/update/reset
- `delete_documents_by_filter()`: filter-based document deletion (backend + service)
- `SearchQuery` builder: 14 new chainable methods (`.crop()`, `.hybrid()`,
  `.vector()`, `.distinct()`, `.attributes_to_retrieve()`, `.attributes_to_search_on()`,
  `.ranking_score_threshold()`, `.show_matches_position()`, `.show_ranking_score_details()`,
  `.retrieve_vectors()`, `.locales()`, `.page()`, `.geo_bbox()`, `.geo_polygon()`)
- `SearchResult` new fields: `ranking_score_details`, `matches_position`,
  `page`, `hits_per_page`, `total_hits`, `total_pages`
- `SearchableMixin.search_displayed_fields` class attribute
- 62 new tests covering all additions

### Fixed

- `SearchQuery.geo_near()` params now correctly translate to backend-recognised
  `geo_point`/`geo_radius`/`geo_sort` keys (previously emitted unused `_geo` key)

## [0.10.0] - 2026-04-04

### Added

- `log_query` parameter on `search()` and `merchandised_search()` (default `True`).
  Pass `False` for system-generated searches (category browse, trending products,
  dynamic filter pages) to keep programmatic queries out of search analytics.

## [0.8.0] - 2026-03-27

### Added

- 6 new optional methods on `BaseSearchBackend` ABC: `get_document`, `get_documents`,
  `facet_search`, `similar_documents`, `compact`, `update_documents`
- `MeilisearchBackend` implementations for all 6 new methods
- `DummyBackend` implementations for all 6 new methods (in-memory)
- `PostgresBackend` implementations for `get_document`, `get_documents`,
  `update_documents` (JSONB merge for partial updates)
- New service functions: `get_document()`, `get_documents()`, `update_documents()`,
  `facet_search()`, `similar_documents()`, `compact_index()`
- New `services/discovery.py` module for facet search and similar documents
- Business rules BR-012 through BR-016 covering new method contracts
- 71 new tests in `test_abc_expansion.py`

### Fixed

- PostgresBackend parameter ordering bug in search queries
- PostgresBackend sort type bug (text vs JSONB for numeric sorting)
- Test infrastructure: PostgreSQL as default test database, URL routing for view tests

## [0.7.0] - 2026-03-26

### Added

- **`bulk_index()` service function**: high-throughput document indexing using NDJSON serialisation and concurrent HTTP sends via `ThreadPoolExecutor`; producer/consumer pipeline with bounded queue for backpressure; single summary `IndexSyncLog` and `documents_indexed` signal instead of per-batch overhead
- **`add_documents_ndjson()` backend method**: `BaseSearchBackend` gains optional `add_documents_ndjson()` with default fallback to `add_documents()`; `MeilisearchBackend` implements native NDJSON ingestion (`Content-Type: application/x-ndjson`); `DummyBackend` implements for testing
- **`bulk=True` parameter on `index_model_instances()`**: opt-in fast path that delegates to `bulk_index()`, creating one summary log and firing one signal at completion instead of per-batch
- **`bulk=True` parameter on `reindex_zero_downtime()`**: populates the temporary index via `bulk_index()` for concurrent NDJSON sends during zero-downtime reindex
- **`progress_callback` parameter** on `index_model_instances()`, `reindex_zero_downtime()`, and `bulk_index()`: receives `(indexed_so_far, total)` after each batch for progress reporting without the service layer knowing about stdout
- **`ICV_SEARCH_BULK_BATCH_SIZE`** setting: default batch size for bulk operations (default `5000`)
- **`ICV_SEARCH_BULK_CONCURRENCY`** setting: number of concurrent HTTP sender threads for bulk indexing (default `2`)
- **Benchmark script** (`benchmarks/bench_bulk_index.py`): standalone script for comparing old vs new indexing paths against a live Meilisearch instance
- 14 new tests covering NDJSON backend methods, `bulk_index()`, bulk model indexing, progress callbacks, and signal/log behaviour

### Changed

- Version bumped to 0.7.0
- `services/__init__.py` exports `bulk_index`
- All existing callers of `index_model_instances()` and `reindex_zero_downtime()` work unchanged: the fast path is opt-in via `bulk=True`

## [0.6.0] - 2026-03-25

### Added

- **Click-through tracking** (FEAT-008): `SearchClick` and `SearchClickAggregate` models for recording and analysing search result click events; `log_click()`, `get_click_through_rate()`, `get_top_clicked_documents()` service functions; `POST /click/` API endpoint for client-side click logging; `icv_search_click_aggregate` management command for daily rollup
- **Demand signal extraction** (FEAT-008): `get_demand_signals()` service function identifies high-volume zero-result queries as unmet demand; returns gap score, trend, CTR, and zero-result rate per query
- **Query clustering** (FEAT-008): `cluster_queries()` groups similar queries by trigram similarity using PostgreSQL's `pg_trgm` extension; returns clusters with representative query, member queries, total volume, and average zero-result rate
- **Auto-synonym suggestion** (FEAT-008): `suggest_synonyms()` finds zero-result queries similar to successful queries; `auto_create_rewrites()` creates `SearchRewrite` rules from high-confidence suggestions; `icv_search_auto_synonyms` management command
- **Query preprocessor hook** (FEAT-008): `ICV_SEARCH_QUERY_PREPROCESSOR` setting configures a callable `(query, QueryContext) -> PreprocessedQuery` for NLP/AI query transformation; runs as step 1.5 in the merchandised search pipeline; extracted filters and sort are merged into search params; failing preprocessors fall back silently (BR-027)
- **`QueryContext` and `PreprocessedQuery` dataclasses** in `icv_search.types`: structured input/output for the preprocessor hook
- **`MerchandisedSearchResult.preprocessed` and `.detected_intent` fields**: expose preprocessor output to consuming projects
- **`icv_search_intelligence` management command**: generates full intelligence reports (popular queries, zero-result queries, demand signals, clusters, synonym suggestions) in text or JSON format
- **`MockPreprocessor` test helper** in `icv_search.testing.helpers`: records calls and returns configurable results for testing preprocessor integration
- **`SearchClickFactory` and `SearchClickAggregateFactory`** in `icv_search.testing.factories`
- **`SearchClickAdmin` and `SearchClickAggregateAdmin`**: read-only admin registrations for click tracking models
- **`ICV_SEARCH_CLICK_TRACKING`** setting: enable/disable click-through tracking (default `False`)
- **`ICV_SEARCH_CLICK_LOG_MODE`** setting: click logging strategy: `"individual"`, `"aggregate"`, or `"both"` (default `"aggregate"`)
- **`ICV_SEARCH_INTELLIGENCE_MIN_VOLUME`** setting: minimum query volume for demand signal extraction (default `5`)
- **`ICV_SEARCH_AUTO_SYNONYM_CONFIDENCE`** setting: confidence threshold for auto-created rewrite rules (default `0.8`)
- **`ICV_SEARCH_QUERY_PREPROCESSOR`** setting: dotted path to query preprocessor callable (default `""`)
- **Business rules BR-020 through BR-029** covering click tracking, demand signals, synonyms, preprocessing, and pipeline integration
- Migration `0005_click_tracking` creating `SearchClick` and `SearchClickAggregate` tables

### Changed

- Version bumped to 0.6.0
- `merchandised_search()` pipeline expanded with step 1.5 (query preprocessing); new `skip_preprocessing` parameter; preprocessing output recorded in `applied_rules` (BR-029)
- `services/__init__.py` expanded to export click tracking, intelligence, and preprocessing functions
- Top-level `__init__.py` now exports `PreprocessedQuery` and `QueryContext`
- `apps.py` validates `ICV_SEARCH_QUERY_PREPROCESSOR` at startup (BR-026)

## [0.5.0] - 2026-03-24

### Added

- **`autocomplete()` service function**: lightweight prefix-match query for typeahead use cases; default `limit=5`, `fields` param maps to `attributesToRetrieve`; does not create `SearchQueryLog` rows regardless of `ICV_SEARCH_LOG_QUERIES` (BR-009)
- **`attributesToRetrieve` support on DummyBackend and PostgresBackend**: when passed to `search()`, filters returned hit dicts to only the specified keys plus `id` (BR-010); Meilisearch already handles this natively
- **`delete_document()` convenience function**: removes a single document by ID; delegates to `remove_documents()` (BR-011)
- **`SearchQueryLogFactory` export**: now exported from `icv_search.testing` (was defined but missing from `__all__`)

### Changed

- Version bumped to 0.5.0
- `services/__init__.py` exports `autocomplete` and `delete_document`
- `testing/__init__.py` exports `SearchQueryLogFactory`

## [0.4.0] - 2026-03-23

### Added

- **Search merchandising layer**: optional feature for controlling search result presentation, gated behind `ICV_SEARCH_MERCHANDISING_ENABLED`
- **`MerchandisingRuleBase`** abstract model: shared fields for query matching (`exact`, `contains`, `starts_with`, `regex`), scheduling (`starts_at`/`ends_at`), activation, priority ordering, and hit count tracking
- **`QueryRedirect`** model (FEAT-001): redirect search queries to a destination URL; supports preserve-query, destination type classification, and HTTP status selection
- **`QueryRewrite`** model (FEAT-002): transparently rewrite queries before execution with optional filter and sort injection; `merge_filters` controls merge vs replace behaviour
- **`SearchPin`** model (FEAT-003): pin documents to fixed positions in results or bury them (`position=-1`); unique constraint on `(index_name, tenant_id, query_pattern, document_id)`
- **`BoostRule`** model (FEAT-004): promote or demote results based on field values; 8 comparison operators (`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `contains`, `exists`); multiplicative weight applied to ranking scores
- **`SearchBanner`** model (FEAT-005): display banners alongside search results with position (`top`, `inline`, `bottom`, `sidebar`), type (`informational`, `promotional`, `warning`), and arbitrary metadata
- **`ZeroResultFallback`** model (FEAT-006): 4 fallback strategies when a query returns no results: `redirect`, `alternative_query` (with retry/word-dropping), `curated_results`, `popular_in_category`
- **`merchandised_search()`** pipeline (FEAT-007): 9-step orchestrator composing redirect check, query rewrite, search execution, pin insertion, boost re-ranking, zero-result fallback, and banner attachment; each step individually skippable via `skip_*` parameters
- **`MerchandisedSearchResult`** dataclass: extends `SearchResult` with `redirect`, `banners`, `applied_rules`, `original_query`, `was_rewritten`, and `is_fallback` fields; `from_search_result()` factory method
- **Merchandising service functions**: `check_redirect()`, `resolve_redirect_url()`, `apply_rewrite()`, `get_pins_for_query()`, `apply_pins()`, `get_boost_rules_for_query()`, `apply_boosts()`, `get_banners_for_query()`, `get_fallback_for_query()`, `execute_fallback()`
- **Search suggestions**: `get_trending_searches()` and `get_suggested_queries()` using existing `SearchQueryAggregate` data
- **Merchandising rule cache**: database rules cached in Django's cache framework with configurable TTL (`ICV_SEARCH_MERCHANDISING_CACHE_TIMEOUT`); automatic invalidation on `post_save`/`post_delete` via signal handlers
- **Merchandising admin**: 6 new admin classes with bulk enable/disable actions, scheduling fieldsets, hit count statistics, and model-specific filters
- **Merchandising factories**: `QueryRedirectFactory`, `QueryRewriteFactory`, `SearchPinFactory`, `BoostRuleFactory`, `SearchBannerFactory`, `ZeroResultFallbackFactory` in `icv_search.testing`
- **`merchandising_enabled`** pytest fixture: sets `ICV_SEARCH_MERCHANDISING_ENABLED=True` and `ICV_SEARCH_MERCHANDISING_CACHE_TIMEOUT=0`
- **`ICV_SEARCH_MERCHANDISING_ENABLED`** setting: feature gate for the entire merchandising layer (default `False`)
- **`ICV_SEARCH_MERCHANDISING_CACHE_TIMEOUT`** setting: cache TTL for rule lookups (default `300` seconds)
- Migration `0004_merchandising` creating all 6 concrete merchandising tables

### Changed

- Version bumped to 0.4.0
- `services/__init__.py` expanded to export all merchandising service functions and `MerchandisedSearchResult`
- Top-level `__init__.py` now exports `MerchandisedSearchResult`

## [0.3.3] - 2026-03-22

### Added

- **`icv_search_setup` management command**: creates `SearchIndex` records for all entries in `ICV_SEARCH_AUTO_INDEX`, syncs settings, and verifies connectivity; supports `--dry-run`
- **Auto-create `SearchIndex` on first use**: `search()`, `index_documents()`, and other service functions auto-create the `SearchIndex` record instead of crashing with `DoesNotExist`

### Fixed

- `SearchQueryAggregate` index names shortened to stay within the 30-character database limit
- Auto-index with `auto_create=False` correctly skips indexing when the `SearchIndex` record does not exist

## [0.3.2] - 2026-03-22

### Added

- **`icv_search_setup` management command**: creates `SearchIndex` records for all entries in `ICV_SEARCH_AUTO_INDEX`, syncs settings to the engine, and verifies connectivity; supports `--dry-run`
- **Auto-create `SearchIndex` on first use**: `search()`, `index_documents()`, and other service functions now auto-create the `SearchIndex` record (and provision it in the engine) instead of crashing with `DoesNotExist`; uses model class metadata from `ICV_SEARCH_AUTO_INDEX` when available

### Fixed

- `SearchQueryLog.hit_count` now records `estimated_total_hits` (total matching documents) instead of `len(result.hits)` (current page size)
- `SearchQueryAggregate` index names shortened to stay within the 30-character database limit
- Auto-index with `auto_create=False` correctly skips indexing when the `SearchIndex` record does not exist (previously the new auto-create in `resolve_index` would override the setting)

## [0.3.1] - 2026-03-22

### Added

- **Aggregate query analytics**: `SearchQueryAggregate` model for day-level query statistics; stores normalised queries with `total_count`, `zero_result_count`, and `total_processing_time_ms` per `(index_name, query, date, tenant_id)` composite key
- **Dual logging strategy**: `ICV_SEARCH_LOG_MODE` setting (`"individual"`, `"aggregate"`, `"both"`) controls whether `search()` writes to `SearchQueryLog`, `SearchQueryAggregate`, or both; defaults to `"individual"` for backwards compatibility
- **Sample rate control**: `ICV_SEARCH_LOG_SAMPLE_RATE` setting (0.0 to 1.0) controls what fraction of individual `SearchQueryLog` rows are written; aggregate counts are always recorded at 100%
- **`get_query_trend()`** service function: day-by-day trend for a specific query from `SearchQueryAggregate` rows; returns date, count, zero-result count, and average processing time per day
- **`clear_query_aggregates()`** service function: delete aggregate rows older than a given number of days (default 90)
- **`cleanup_search_query_aggregates`** Celery task: periodic cleanup of old aggregate rows (90-day default retention)
- **`SearchQueryAggregateFactory`** in `icv_search.testing` for test data
- **`SearchQueryAggregateAdmin`**: read-only admin with `date_hierarchy` and list filters
- Migration `0003_searchqueryaggregate` for the new aggregate model

### Changed

- Version bumped to 0.3.1
- `get_popular_queries()`, `get_zero_result_queries()`, and `get_search_stats()` now dispatch based on `ICV_SEARCH_LOG_MODE`: aggregate mode reads from `SearchQueryAggregate` sums instead of counting individual log rows
- Celery `shared_task` fallback (when Celery is not installed) now correctly handles `bind=True` tasks by injecting a fake task instance with a `retry()` method

## [0.3.0] - 2026-03-22

### Added

- **Search result highlighting**: `SearchResult.formatted_hits` and `get_highlighted_hits()` helper; pass `highlight_fields`, `highlight_pre_tag`, `highlight_post_tag` to `search()`; supported across all three backends (Meilisearch `_formatted`, PostgreSQL `ts_headline()`, DummyBackend substring wrapping)
- **Facet distribution on all backends**: DummyBackend and PostgreSQL now compute `facet_distribution` when `facets` param is passed; previously Meilisearch-only
- **Ranking scores**: `SearchResult.ranking_scores` list and `get_hit_with_score()` helper; Meilisearch extracts `_rankingScore`, PostgreSQL uses `ts_rank`, DummyBackend computes term-frequency scores; pass `show_ranking_score=True` to enable on Meilisearch
- **Matching strategy**: `matching_strategy` param on `search()` maps to Meilisearch's `matchingStrategy` (`"all"`, `"last"`, `"frequency"`)
- **Geo-distance search**: `geo_point`, `geo_radius`, `geo_sort` params on `search()`; Meilisearch uses native `_geoRadius`/`_geoPoint`, DummyBackend and PostgreSQL use Haversine calculation; `_geoDistance` preserved on hits; `SearchableMixin.search_geo_field`, `search_lat_field`, `search_lng_field` for automatic `_geo` document generation
- **Soft-delete awareness**: `SearchableMixin.get_search_queryset()` automatically excludes records with `is_deleted=True` or non-null `deleted_at`; `search_exclude_soft_deleted` attribute to opt out; auto-index `_handle_post_save` removes soft-deleted instances from the index
- **`get_task()` service function**: poll async engine task status, returns normalised `TaskResult`
- **`get_index_settings()` service function**: retrieve live engine-side settings for an index
- **`multi_search()` service function**: execute multiple queries in a single request; Meilisearch uses native `POST /multi-search`, other backends loop
- **Synonym management**: `get_synonyms()`, `update_synonyms()`, `reset_synonyms()` service functions
- **Stop-word management**: `get_stop_words()`, `update_stop_words()`, `reset_stop_words()` service functions
- **Typo tolerance management**: `get_typo_tolerance()`, `update_typo_tolerance()` service functions
- **`SearchQuery` fluent query builder**: chainable DSL: `.text()`, `.filter()`, `.sort()`, `.facets()`, `.highlight()`, `.geo_near()`, `.limit()`, `.offset()`, `.with_ranking_scores()`, `.matching_strategy()`, `.tenant()`, `.user()`, `.metadata()`, `.execute()`, `.paginate()`; exported at top level
- **Search analytics**: `SearchQueryLog` model for query logging; `ICV_SEARCH_LOG_QUERIES` and `ICV_SEARCH_LOG_ZERO_RESULTS_ONLY` settings; `get_popular_queries()`, `get_zero_result_queries()`, `get_search_stats()`, `clear_query_logs()` service functions; `cleanup_search_query_logs` Celery task; admin registration (read-only)
- **`ICVSearchTenantMiddleware`**: request-scoped tenant context via `threading.local()`; `get_current_tenant_id()` for automatic tenant injection in service functions; explicit `tenant_id` always takes precedence
- **`ICVSearchCache`**: optional search result cache layer using Django's cache framework; `ICV_SEARCH_CACHE_ENABLED`, `ICV_SEARCH_CACHE_TIMEOUT`, `ICV_SEARCH_CACHE_ALIAS` settings; automatic invalidation on `documents_indexed`/`documents_removed` signals
- **`SearchQueryLogFactory`** in testing utilities
- Migration `0002_searchquerylog` for the new analytics model

### Changed

- Version bumped to 0.3.0
- `search()` now accepts optional `user` and `metadata` keyword arguments for analytics logging
- `SearchResult.from_engine()` now strips `_rankingScore` from plain hits (alongside `_formatted`); `_geoDistance` is intentionally preserved
- `services/__init__.py` expanded from 15 to 33 exported functions
- Top-level `__init__.py` now exports `SearchQuery`

## [0.2.0] - 2026-03-22

### Added

- `ICVSearchPaginator` and `ICVSearchPage`: Django `Paginator` subclass for search results that uses `estimated_total_hits` instead of `queryset.count()`; includes `is_estimated` flag and `display_count()` helper for approximate result counts
- `facet_distribution` field on `SearchResult`: normalised from the engine response (`facetDistribution`/`facet_distribution`); no longer need to dig into `.raw`
- `SearchResult.get_facet_values(facet_name)`: convenience method returning facet values sorted by count descending
- Range filter support (`__gte`, `__gt`, `__lte`, `__lt`) in filter dicts: works across Meilisearch, PostgreSQL, and Dummy backends
- `/health/` JSON endpoint via `icv_search.urls`: returns `{"status": "ok"}` (200) or `{"status": "unavailable"}` (503) for load balancer probes
- `reindex_zero_downtime()` service function: creates a temporary index, populates it, then atomically swaps via Meilisearch's `/swap-indexes`; falls back to `reindex_all()` when the backend does not support swaps
- `reindex_zero_downtime_task` Celery task
- `swap_indexes()` method on `BaseSearchBackend` (optional, raises `NotImplementedError` by default), with implementations on `MeilisearchBackend` and `DummyBackend`
- `ICV_SEARCH_DEBOUNCE_SECONDS` setting: when > 0, batches rapid auto-index signals into a single `add_documents` call after the debounce window; uses Django cache for the buffer
- `flush_debounce_buffer` Celery task for draining the debounce buffer

### Changed

- Version bumped to 0.2.0
- Licence changed to MIT

## [0.1.0] - 2026-03-14

### Added

- Backend abstraction layer with `BaseSearchBackend`
- `MeilisearchBackend`: default backend using httpx directly
- `PostgresBackend`: zero-infrastructure full-text search using Django's built-in PostgreSQL search
- `DummyBackend`: in-memory backend for testing without external services
- `SearchIndex` and `IndexSyncLog` models with optional icv-core integration
- `SearchableMixin` for declaring Django models as indexable
- Auto-indexing via `ICV_SEARCH_AUTO_INDEX` configuration with `post_save`/`post_delete` signal handlers
- `skip_index_update()` context manager for bulk operations
- Index management services: `create_index()`, `delete_index()`, `update_index_settings()`, `get_index_stats()`
- Document services: `index_documents()`, `remove_documents()`, `index_model_instances()`, `reindex_all()`
- Search service with Django-native filter dicts and sort lists
- Normalised response types: `TaskResult`, `SearchResult`, `IndexStats`
- Multi-tenancy support via configurable tenant prefix callable
- Signals: `search_index_created`, `search_index_deleted`, `search_index_synced`, `documents_indexed`, `documents_removed`
- Celery integration for async indexing and periodic sync tasks
- Management commands: `icv_search_sync`, `icv_search_reindex`, `icv_search_health`, `icv_search_create_index`, `icv_search_clear`
- Testing utilities: `SearchIndexFactory`, `IndexSyncLogFactory`, pytest fixtures, test helpers
- Comprehensive test suite with 90%+ coverage
