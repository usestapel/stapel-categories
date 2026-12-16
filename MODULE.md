# stapel-categories — MODULE.md

> Agent-facing map of this module: what it provides, where to extend it
> without forking, and what not to do. Kept in the same PR as any change
> to a seam. See also README.md and CHANGELOG.md.

## What this module provides

- A hierarchical **Category** tree (django-treenode) with revision-synced,
  soft-deletable nodes, CDN icon references (claimed, see below), and an ordered M2M to
  Features through `CategoryFeature(order)`.
- **Icon claims** (since 0.26.0): `Feature.icon`, `Category.catalog_icon` and
  `Category.carousel_icon` are `CdnRefField` columns (stapel-core). Each model
  claims its icons by construction under the frozen keys
  `categories/feature/<pk>` and `categories/category/<pk>`: every `save()`,
  `bulk_create` and delete publishes the diff. A hash ref uploaded through
  stapel-cdn is claimed; a named asset or a URL in the same column is
  ignored. Soft-deleted and retired rows keep their icons; a hard delete
  releases them. Without a CDN module installed the claim is a no-op. Never
  write an icon column with `QuerySet.update()` / `bulk_update()` (core raises
  `UntrackedCdnRefWrite`); use `stapel_core.django.cdn.claims.update`.
- A parallel **Feature** tree whose typed `config` JSONField is validated by
  **stapel-attributes**. Feature inheritance walks self + ancestors
  (`Category.get_all_features`); `copy_parent_features` seeds a new child from
  its parent.
- **Conditional rules and form metadata** on each Feature, siblings of the
  flags rather than parts of `config`: `rules` (stapel-attributes' closed
  grammar — require/show/hide/forbid_option/limit), plus `description`,
  `example`, `default`, `hints` and `group`. `Feature.clean()` parses the rule
  set and checks the hint shape; `validators.feature_warnings(category)`
  reports (never raises) a rule condition or `optionsRef.parentFeature` naming
  a slug the category does not define — the only question the *whole* resolved
  set can answer.
- **The disclosure axis** `Feature.visibility` — `public` (default) / `owner`
  / `staff`: which audience may READ a stored value, for attributes that
  *identify* a specific unit (VIN, IMEI, serial, registry number) rather than
  describe it. Orthogonal to `mandatory` — a non-public feature is still
  required, validated, stored and moderated. This module only RECORDS the
  decision and carries it across every boundary (`feature_defs()`, the
  serializers, the editor, the fixtures, `categories.features`); the hiding
  itself is stapel-listings', off the stamp the attribute engine writes into
  each value. The one behaviour owned here: a non-public feature is never a
  title and never a badge — `clean()` and `save()` both force the two flags
  off, so no row can claim otherwise. Changing the axis on a live catalogue is
  not complete until `listings_reproject_features` re-stamps stored values.
- **The buyer-facet opt-out** `config["facet"]` — `false` when the category
  does not offer the feature as a filter axis; **absent means true**, so a
  definition that says nothing keeps the behaviour it had before the key
  existed. It rides in `config` (an engine-level key, allowlisted out of
  stapel-attributes' unknown-key warning by `validation.ENGINE_CONFIG_KEYS`)
  because it is not an input to value validation: nothing about a value
  changes, only whether the panel offers it. This module stores it verbatim
  and carries it across every boundary the disclosure axis crosses — the
  loader, the export, an inline per-category override, the admin form, the
  feature editor and `categories.features` — and `tests/test_facet_optout.py`
  is the standing gate on all of them; the READING is stapel-search's
  (`facets._is_facetable`). It exists for the field no library can classify
  from its type: the parcel's weight/length/height/width and the wholesale
  block are metadata about the SALE, while the same `int` one category over is
  a real filter. A live stand's «Аквариум» offered a buyer nothing but those
  four delivery numbers.
- **The composite `group`** (stapel-attributes 0.6.0) is the one feature type
  whose `config` carries other feature definitions: `config.fields` is a list
  of full FeatureDefs and the value is a list of rows keyed by child slug.
  Nothing here special-cases it — `config` is stored verbatim and validated by
  the engine, which enforces the boundaries (nesting depth 1, no `header`
  child, no `rules` on a child) and reports them on the `config` field. Two
  places DO have to know: `translation_keys` walks a group's children (they are
  not catalog rows, so nothing else reaches their names and option labels), and
  `docs/schema.json` names `GroupConfig`/`GroupDto` in both discriminators.
  Both are gated — `tests/test_feature_group_kind.py` for the crossings,
  `tests/test_resolved_feature_contract.py` for the shape.
- The **feature editor**: a keep/add/edit/inherit/remove/create/replace action
  model with descendant propagation and a draft→apply lifecycle (draft is API
  state, not a textarea). Plus children CRUD/reorder/undelete and convert-type
  (select↔string).
- A revision-sync **HTTP API** for Category & Feature (list/retrieve, carousel,
  `/features`, `/children`, bulk-commands, feature-editor draft/apply,
  validate-dto / validate-configs). The public category payload is a **frozen
  key set** (`tests/test_public_read.py::PUBLIC_CATEGORY_KEYS`): every
  anonymous read serves the same projection, and `external_id` /
  `external_source` — the source catalogue's own node ids — are NOT in it
  (0.13.0). Provenance is an operator fact: it stays on the Django admin, the
  staff bulk serializer and the staff write serializer
  (`CategoryStaffSerializer`, served on create/update only).
- **Three public tree reads that share one visibility rule** (`roots`,
  `{id}/children`, `by-slug/{slug}`). `roots` returns the top-level
  categories and `by-slug` resolves a storefront URL segment to one category;
  before 0.12.0 neither existed, so a client that wanted either had to list
  the whole table and filter it client-side. All three go through
  `views.visible_categories()` — one definition, so they cannot drift into
  showing different catalogues — and all three carry
  `Cache-Control: public, max-age=TREE_CACHE_TIMEOUT`. `roots` also caches
  server-side under a key fingerprinted by the tree's revision state (the
  `categories.suggest` mechanism), so an edit retires the entry immediately
  instead of waiting out a TTL.
- **How a node's children are presented** — `children_as`, one of `tiles`
  (the children are real subcategories: a grid of destinations), `chips`
  (the children partition ONE attribute template — new/used, buy/sell/rent,
  boys/girls — and belong on a chip row over the parent's own feed) or
  `transparent` (browsing SKIPS this node: its children appear where it
  would, and its own page is its parent's). Children
  of a `chips` parent keep their ids, paths and URLs and stay the placement
  target of a listing; only the presentation changes — and the same holds for
  a `transparent` node itself.

  `transparent` is the import wrapper: a level a catalogue keeps for
  placement that nobody should have to browse through («Предложение услуг»
  standing between a root and the 34 groups that are the real level). It is
  AUTHORED only, and that is the point — "this level is not worth a page" is
  an editorial judgement made by reading a whole catalogue, and no signal on
  the tree can stand in for it. `derive_children_as` never emits it, never
  overwrites it and never captions it (a skipped node draws no chip row).
  `set_children_as --path <slug/path> --value transparent` applies a census
  list without the admin: idempotent, every path resolved before any is
  written, and it prints what changed.

  A `chips` or `transparent` parent that declares nothing itself answers the
  UNION of
  its children's schemas on every features read — it draws the feed for the
  whole partition, so its filters are every filter the partition offers. A
  transparent node draws no page at all, but a composer walking through it
  still asks it what it types, and a wrapper's own links are empty by
  construction; for SCHEMA purposes only, it takes the chips rule.
  A feature only some children carry is marked `partial: true` with
  `carried_by` naming them, and its config is merged from those children
  alone. Divergent configs widen (lowest lower bound, highest upper bound,
  union of options) and carry `divergent: true`; `X-Effective-From` /
  `effective_from` says the list came from the children. Own features win
  outright: own only.

  The axis a chip row splits on has a name of its own — `children_axis_label`
  on the PARENT, because no chip can name the axis without the others. One
  optional column holding a translation key (like `name`), empty by default:
  a storefront then draws the row uncaptioned, which is what every catalogue
  did before the key existed. It needs no derivation cache the way
  `children_as` does — the values `derive_children_as` can emit are a closed
  set of keys, so the command recognises its own previous answer and never
  touches authored text.

  Stored as TWO columns, because the question has two independent answers and
  one column loses one of them: `children_as` is the AUTHORED intent (`auto`
  by default, meaning "nobody has decided") and `children_as_derived` is the
  derivation's cache. Written into one column, a derived value would be
  indistinguishable from an authored one, so the next run would refuse to
  touch its own output and the derivation would be a one-shot rather than the
  re-runnable step a catalogue import needs. Readers never see either raw
  "Has children" is the LIVE count — `Category.live_children`, whose rule is
  `visible_categories()`, the one every tree read answers to. Not
  django-treenode's `tn_children_pks`/`tn_children_count`: those are structure
  columns counting soft-deleted and retired rows (a live stand read
  `tn_children_pks: "68,67,221"` where `/children/` returned one row), and
  treenode recomputes them from the whole table on any structural change, so
  they cannot be corrected in place. Every public read therefore also carries
  `children_pks` and `children_count` — literally what
  `GET /categories/{id}/children/` returns, in the same order — and a client
  rule (leaf-ness, a one-child wrapper check) reads those. The raw column
  stays on the payload for the revision-sync feed's consumers. The reads
  prefetch each row's live children in one query (`views.with_live_children`),
  so a page of N costs no query per row.

  value: every public serializer carries `Category.resolved_children_as` —
  authored wins (served verbatim, `transparent` included), else the cache,
  else `tiles`, and `null` on a childless node — a childless one authored
  `transparent` included, since with no children there is nothing to show in
  its place.
  It is three columns already on the row, so a page of N categories costs no
  extra query to say it.

  `derive_children_as` answers the `auto` rows and prints what it decided:
  node path, decision, the SIGNAL that carried it and the number behind it.
  Three signals, reported apart because they are wrong about different
  things — `structure` (a child that has children of its own is a branch),
  `schema` (pairwise Jaccard ≥ 0.5 over the children's own feature key sets:
  a partition of one template is a set of children asking the same questions)
  and `vocabulary` (the child NAMES fall in one partition group — matched
  against the whole child set, never a single name, so a shelf with one
  «Новые» on it stays a shelf). A vocabulary match outranks structure and the
  report says `vocabulary>structure` where it did: `Квартиры` →
  `Продам`/`Сдам`/`Куплю`/`Сниму` is one partition whether or not `Продам`
  splits further, and each branch child is then a parent whose own children
  are decided by these same rules. `structure` is a veto only where the names
  say nothing and schema overlap is the sole signal. The
  vocabulary is data in the command, not in the model: it is a fact about the
  catalogues a deployment imports, and in the model every deployment would
  inherit one market's words. Nothing in the derivation reads
  `external_id`/`external_source` — a rule keyed on an importer's node ids
  would silently do nothing for the next supplier. Dry run by default;
  `--apply` writes only `children_as_derived`, only where `children_as` is
  still `auto`, and with the guard repeated in the UPDATE so a value authored
  mid-run still wins. The AUTHORED column travels in the catalogue fixture —
  a presentation decision must survive DB → fixture → DB, since the fleet
  bakes fixtures into images; the derived cache does not travel.
- **The nested tree read** `GET /categories/api/v1/tree/?depth=N` (1..4,
  default 3): the visible catalogue in one call, one query and one cached
  response, carrying `id`, `slug`, `name`, `path`, `catalog_icon`,
  `children_as`, `children_count` and `children`. `children_count` is over
  LIVE rows and over the whole visible set, not the depth-capped slice: at the
  cap `children` is empty and the count is what tells a menu there is another
  level to ask for. `path` is the ancestor ids root→self,
  `/`-joined — the exact form a search query's `category` parameter takes.
  Assembled from the same `visible_categories()` the other three reads answer
  to, ordered the same way at every level, and nested in Python off
  django-treenode's denormalised ancestry rather than a query per level. A
  desktop mega-menu built from `roots` + one `children` call per node is a
  request per branch on the storefront's coldest page; this is the door for
  that. Out-of-range `depth` is clamped, not refused — every answer it could
  give is still a correct prefix of the tree that was asked for.
- A **comm surface**: Functions `categories.features` (resolved schema for a
  category), `categories.path` (root->leaf ancestry for a batch of categories),
  `categories.by_slug` (the same ancestry keyed by slug, so a page addressed
  by slug can ask for its own feed), `categories.names` (batch of ids ->
  display name + slug),
  `categories.children` (one rung of the cascade — a node's active children
  in storefront order, null for the roots) and
  `categories.suggest` (category NAMES matched for a type-ahead, answered
  with their ancestry), plus emitted Action `category.changed`.
- **Catalog fixtures sync** (`export_catalog` / `load_catalog` management
  commands): a byte-stable, natural-key JSON snapshot of the live catalog in a
  host project's `fixtures/catalog/`, reconciled back into a DB via a 3-way
  diff with an honest conflict policy — see below.

### Ownership boundary with stapel-attributes

This module owns the **tree, inheritance, ordering and editor lifecycle**. The
**attribute engine** — the feature-type registry, per-type Config/DTO/DAO
classes, config/value validation (`validate_feature_config`,
`validate_dto_structured`, `validate_configs_structured`), polymorphic
serializers, and the schema-driven admin config-editor widget — lives in
**stapel-attributes** and is imported. Do not re-add a `feature_types` module
here; register new attribute types in stapel-attributes (its `EXTRA_TYPES`
registry), not here.

The **shape** of a feature definition is likewise upstream's:
`stapel-attributes/docs/feature-def.schema.json` is the canon (§68 — one JSON,
a fan of emitters). `schemas/functions/categories.features.json`'s
`$defs.ResolvedFeature` is one of those emitters and is gated against it by
`tests/test_resolved_feature_contract.py`: every canon property except `config`
must be present and required here. The canon is read from a sibling checkout
when the workspace has one and from the installed package otherwise (it is
package data), so the gate never degrades to a skip. When upstream adds a
`FeatureDef` field, that test fails until this module carries it — through
`feature_defs()`, the serializers, the editor, the fixtures and the admin.

### Children that are not rows (`branching.py`, 0.22.0)

Two additive columns on `Category`, both empty by default, and one table —
together they let a catalogue describe a level without inventing a second
tree:

- `children_axis_tag` — the external tag of the field a branch splits on,
  beside the human caption `children_axis_label`. Where the tree does NOT
  split, the same tag rides a leaf as an ordinary Feature; without the tag
  there is nowhere to record that the level and the field are one question.
- `children_expand_by` — the slug of one of this node's own features whose
  closed value set IS its children. `GET /tree/` and `GET /{id}/children/`
  answer with **virtual** children (`virtual: true`, `name`, `value`, and a
  `{feature: value}` filter pair), no ids, no slugs, and **no rows written**.
  Values come from an inline option set, or — for a referential type — from
  the registered vocabulary resolver IF it offers the optional reader
  `terms(vocabulary, level) -> [(code, label)]`; the four-question
  `VocabularyResolver` protocol cannot list a level, so a resolver without
  that reader yields no values rather than a guess.
- `CategoryLink` — a pointer drawn among a category's children at the index
  its `order` names, with the target's own slug, address and breadcrumbs
  behind it (`linked: true`; `label` overrides the displayed name). Curated
  groups and cross-root sections are this table, not a second node.

Both refusals of a mis-authored expansion — a feature the category does not
have or cannot enumerate, and a node that has real children *and* expands —
are one function (`branching.expansion_error`), reported by the staff write
(400) and by the `stapel_categories.E001` system check over the whole table.

## Extension points (fork-free)

### Settings — `STAPEL_CATEGORIES` namespace (`conf.py`)

Resolution order per key: `settings.STAPEL_CATEGORIES[key]` -> flat Django
setting of the same name -> environment variable -> default. Read lazily.

| Key | Default | Semantics | What it customizes |
|---|---|---|---|
| `CAROUSEL_CACHE_TIMEOUT` | `300` | value | Seconds the `carousel` action caches its response. |
| `TREE_CACHE_TIMEOUT` | `300` | value | Seconds the public tree reads (`roots`, `{id}/children`, `by-slug/{slug}`) are cacheable for, and the ceiling on the server-side `roots` entry. The storefront's cold path — the first thing every visitor asks for and the last thing that changes. |
| `FEATURE_DISPLAY_CACHE_TIMEOUT` | `60` | value | Seconds an admin feature display label is memoized. |
| `FEATURE_RENAME_HOOK` | `"auto"` | **REPLACE** (comm Function name, single provider) | The Function `load_catalog --rename-features` calls to move the stored answers when a feature SLUG is renamed. `"auto"` resolves to `listings.rename_feature_keys` when stapel-listings is installed and to nothing when it is not; `""`/`"none"` says there is no second half, and the loader then makes the operator confirm that with `--no-hook` rather than infer it. |
| `DISPLAY_TRANSLATOR` | `stapel_categories.translation.identity_translator` | **REPLACE** (dotted path, single strategy) | Callable `(key: str) -> str` that renders a translation key for `__str__`/admin display. Default is identity — the module stores keys, not resolved text. Point it at a translation backend (e.g. a wrapper over the `translate.resolve` comm Function) to show resolved names. |

There are no open (merge) registries in this module — the one registry that
matters, the feature-type registry, is owned by stapel-attributes.

### Serializer seams (`views.py`)

Both viewsets are DRF `ModelViewSet`s; swap serializers by subclassing and
overriding `serializer_class` / `get_serializer_class`, then remount the URL.

| ViewSet | Default serializers |
|---|---|
| `CategoryViewSet` | `CategorySerializer` (+ `CategoryBulkSerializer`, `CategoryBulkCommandSerializer`, feature-editor serializers) |
| `FeatureViewSet` | `FeatureCompactSerializer` (list) / `FeatureCreateUpdateSerializer` (write) / `FeatureSerializer` (detail) |

### Feature-editor extension points (`feature_editor.py`)

The editor is a pure function over `FeatureEditorItem`s
(`apply_feature_editor_changes(category, items, base_revision)`), separate
from the HTTP layer — call it directly from a management command or a host
workflow. The action set (`keep/add/edit/inherit/remove/create/replace`) and its
descendant-propagation rules are the module contract; adding an action is an
upstream change (it also needs an editor-serializer choice + a UI action in the
attributes-based front end).

**Invariants enforced server-side** (not just in the UI): `edit`/`remove` are
rejected for a slug inherited from the parent (raise `FeatureEditorError`);
`inherit` must keep its source feature's slug; `replace` only swaps another
version from the same feature tree; `edit` runs through `Feature.save()` +
`clean()` so it re-versions the feature, fans `category.changed` out to every
category carrying it, and validates the config. Resolved-schema dedup is by
**slug** (nearest version wins), so an `inherit` override actually takes effect
downstream.

**Concurrency**: `apply` `select_for_update`-locks the category and its whole
subtree (deterministic pk order) up front. `base_revision` (echoed from the
feature-editor state's `revision`) is required and checked optimistically — a
mismatch raises `FeatureEditorConflict` (HTTP `409`), closing the lost-update
where a stale editor's keep-list erases a concurrent add. The draft is editor
scratch state: it is persisted column-only (no revision bump, no
`category.changed`), so autosaves and the post-apply draft clear are
revision-neutral.

### Admin UI

The Feature `config` field renders through stapel-attributes'
`ConfigEditorWidget`, resolved via `get_config_editor_widget("config")` so a
host can swap it with the attributes `ADMIN_WIDGETS` seam. Restyling, locales
and extra assets are attributes' seams (`ADMIN_EXTRA_CSS/JS`, `ADMIN_LOCALES`)
— see stapel-attributes MODULE.md. The feature-editor / children-editor screens
consume attributes' Lit components; this repo owns only their server side.

### Admin categories — `@access` declarations (admin-suite AS-5)

Every model in `models.py` carries (or implicitly defaults to) a
`stapel_core.access.access` category — one declaration, consumed by admin
visibility, default staff rights, and the audit report (admin-suite §0).
Undecorated = `business` (visible, staff-manageable) and is the correct,
zero-effort default for domain tables.

All three models here are `business` and stay undecorated — none fit `ops`
(outbox/dedup/audit-log/TTL-junk machinery) or `secret` (token/key/credential
carriers):

- `Category` — the module's core taxonomy table; the admin-suite doc's own
  verbatim `business` example. `RevisionMixin` only adds `revision`
  (monotonic sync counter) and `deleted` (soft-delete flag) fields directly
  on the model — it does not introduce a separate revision-log/audit-trail
  model, so there is no shadow `ops`-shaped table to classify here.
- `Feature` — the parallel attribute-definition tree (name, typed `config`,
  display flags). Same `RevisionMixin` fields, same reasoning; it holds
  catalog metadata, not credentials or machinery journals.
- `CategoryFeature` — a plain through table (`category`, `feature`, `order`)
  recording M2M ordering. No timestamps, no delivery/dedup semantics, no
  sensitive fields — an ordinary junction row, not an `ops` journal.

No decorator changes were made and `admin.py` (`CategoryAdmin`,
`FeatureAdmin`) is untouched — there is no ops/secret model here to route
through `StapelModelAdmin`.

### comm surface

| Kind | Name | Payload | Schema |
|---|---|---|---|
| Function (provides) | `categories.features` | `{category_id}` -> `{category_id, revision, features:[ResolvedFeature]}` | `schemas/functions/categories.features.json` |
| Function (provides) | `categories.path` | `{category_ids:[id,...]}` -> `{"<id>": ["<root_id>",…,"<id>"]}` | `schemas/functions/categories.path.json` |
| Function (provides) | `categories.by_slug` | `{slugs:[str,...]}` -> `{"<slug>": ["<root_id>",…,"<id>"]}` | `schemas/functions/categories.by_slug.json` |
| Function (provides) | `categories.names` | `{ids:[id,...]}` -> `{names: {"<id>": {name, slug}}}` | `schemas/functions/categories.names.json` |
| Function (provides) | `categories.children` | `{parent_id: <int\|null>}` -> `{parent_id, children:[{id, slug, name, children_count}]}` | `schemas/functions/categories.children.json` |
| Function (provides) | `categories.suggest` | `{terms:[folded,...], limit}` -> `{categories:[{id, slug, name, path, path_ids, depth, match}]}` | `schemas/functions/categories.suggest.json` |
| Action (emits) | `category.changed` | `{category_id, revision}` | `schemas/emits/category.changed.json` |

`category.changed` is emitted from post-save signals on Category (and per
affected category on Feature save) so consumers invalidate any cached
`categories.features` result. The `categories.features` payload is a consistent
`(revision, features)` snapshot: the revision is re-read on both sides of the
feature resolution and retried until stable, so a concurrent apply never yields
a torn pair (old revision + new features) a consumer would cache under the wrong
revision. Emission goes through the transactional
outbox; `Category.save` / `Feature.save` wrap the row write and the signal
emits in one `stapel_core.comm.mutate_and_emit()` block, so the row and its
invalidation events commit together or not at all.

`categories.path` answers ancestry from django-treenode's denormalized
`tn_ancestors_pks` — one query for a whole batch, no tree walk and no second
hierarchy of our own. Its segments are category **ids**, not slugs: the
declared consumer (stapel-search's `CATEGORY_PATH_FUNCTION`, canonical name
`categories.path`) feeds the last segment of a requested path straight back
into `categories.features`, whose payload is typed as an integer id. An id
with no row is absent from the answer rather than mapped to an empty path, so
"no such category" stays distinguishable from "a root category" (whose path is
one element long).

`categories.by_slug` is that same ancestry over the other unique key.
`Category.slug` is unique across the whole tree, so one leaf slug is a
complete address, and a storefront page at `/c/avtomobili` can ask
stapel-search for its own feed without holding an id. The consumer
(`CATEGORY_SLUG_FUNCTION`) declared the name before any provider answered it,
and until one did every slug segment degraded. The conventions are
`categories.path`'s: ids as strings, an unknown slug simply absent — that
absence is what the consumer turns into a 400, so it is never an error, an
empty list or a null — and an inactive row still answers (a listing can sit
in a category retired after publication) while a soft-deleted one does not.

`categories.names` is the caption counterpart: a batch of bare category ids
in, `{"<id>": {name, slug}}` out — keys as strings on both sides of the wire
(the `categories.path` rule), names rendered through the `DISPLAY_TRANSLATOR`
seam exactly as `categories.suggest` renders them. It exists because a
consumer holding path IDS (stapel-search's goods-driven suggest rows) had no
fleet Function that answers "what is 163 called?" — `path` answers id-paths
and `suggest` answers terms — and re-deriving names from a projection is the
seam defect the comm surface exists to prevent. Deleted rows and unknown ids
are absent from the mapping (stale ids degrade to no caption, not an error);
inactive rows still answer, because a listing can sit in a category retired
after publication. The batch is schema-capped at 200.

`categories.children` is the cascade rung: `{parent_id}` (null for the top)
in, that node's ACTIVE children out, ordered as the tree HTTP views order
them (`-tn_priority`, then `id`) so a walker over comm — svc-agent
descending the catalogue "give me the children of X" at a time — sees the
same rungs in the same order a buyer sees in the storefront. Each child
carries `children_count`, its own number of active children (0 = leaf), so
the walker knows the bottom without a second call. An unknown, inactive or
deleted `parent_id` raises `LookupError` (the `categories.features`
convention) — "no such rung" stays distinguishable from a leaf's empty
list. Visibility is deliberately narrower than the HTTP reads'
`visible_categories()`: those keep inactive rows and ship the `active` flag
for a client to grey out, but this Function's caller is choosing where to
step next, so an inactive category is not a rung at all — on the row, in
the counts, and as a parent. Names render through `DISPLAY_TRANSLATOR`,
exactly as `names` and `suggest` do.

`categories.suggest` matches category names for a type-ahead. «Шорты» is not
one category — it is a leaf under men's, under women's and under children's
clothing, and the ancestor path is the only thing that tells the three apart
in a dropdown — so `path` (display names) and `path_ids` (the same ancestry as
ids) travel together in one answer: a consumer needs the first to render a row
and the second to navigate it, and deriving one from the other outside this
module means a second call and a second chance to disagree with the tree.

Visibility is **inherited**: `active=False`, `is_test` and soft-deleted rows
are excluded, and so is a live leaf hanging under a retired ancestor, because
it is not reachable in the catalogue and offering it navigates a buyer into a
page that is not there.

What it deliberately does not own is the query language. Terms arrive already
folded and already expanded — synonyms, transliteration — by whoever asked;
a second normalizer here would be a second answer to "what did the user mean",
and the declared consumer (stapel-search 0.7's `CATEGORY_SUGGEST_FUNCTION`)
has exactly one. `match: prefix | substring` is reported and not ranked on:
the caller ranks by live listing count, and only the caller has that number.

Matching happens in Python over a folded name index built from ONE read of
the tree and cached under a fingerprint of the tree's revision state, so a
mutation retires it at once and an unchanged tree costs a single cheap
aggregate. It is not SQL because `LOWER()` is ASCII-only on SQLite: a database
case function would answer «Шорты» to a Postgres deployment and nothing to a
SQLite one, which is the class of divergence that makes a test suite agree
with a stand that is wrong. `functions.fold` is the wire normal form the
schema documents — `ё` folds into `е` because users type both, Cyrillic
diacritics are kept because NFD would merge «мой» into «мои».

## Catalog fixtures (`export_catalog` / `load_catalog`)

`python manage.py export_catalog` writes the live catalog to byte-stable JSON
in `<BASE_DIR>/fixtures/catalog/` (override with `--out DIR`): `features.json`
(root feature definitions, keyed by `slug`), `categories.json` (tree edges via
`parent_slug` + each category's *materialized* ordered feature list), and a
`.sync-state.json` sidecar (content-hash per natural key + `max_revision`,
export's pre-filter base — the sidecar a *load* rewrites deliberately omits
`max_revision` so a post-load export never falsely skips) that `load_catalog`
uses as its 3-way-diff base. `parent_slug` always references a record in the
same file: children of filtered-out parents (soft-deleted / `is_test`) are
re-parented to the nearest exported ancestor. Design:
`docs/catalog-fixtures-sync.md`.

The fixture's contract is **taxonomy + features; presentation is the
operator's** (0.13.0). `catalog_icon` / `carousel_icon` / `carousel_enabled`
still travel in `categories.json` (an export→restore of a whole stand keeps
its curation) but are excluded from the 3-way content hash on every side
(`catalog_fixtures.category_sync_view`, sidecar `STATE_VERSION` 3), and the
loader writes them **only when it creates the row** — a catalogue re-import
can never reset a curated carousel again. `tn_priority` was already
fixture-invisible; these three now follow the same ownership.

`links.json` is the third file (0.22.0) — one record per `CategoryLink`,
optional, and out of the category records on purpose: an edge belongs to two
of them and would move whichever record it was written into whenever the
other end moved. Its shape:

```json
[{"source": "<slug>", "target": "<slug>",
  "source_external_id": "<id>", "target_external_id": "<id>",
  "order": 0, "label": "", "external_source": "<who authored it>"}]
```

Both ends resolve by `external_id` first (it survives a source-side rename
the file's own slug column may already have moved) and by `slug` otherwise;
`order`, `label` and `external_source` are always written. **A load rewrites
only the `external_source` values its own file names** — it deletes and
recreates those and never looks at another author's, so an operator's links
(`external_source: "storefront"`, authored in the admin) survive every
re-import. This is `children_as`'s discipline one table over: a fixture never
overwrites what somebody else authored. An absent `links.json` says nothing
about links and touches none; the one case this cannot express is "the last
link of source X is gone", since a file naming X nowhere no longer owns X.

Two category keys joined the same "written only when set" rule in 0.22.0:
`children_axis_tag` (the source catalogue's own identifier for the field a
branch splits on) and `children_expand_by` (the slug of the feature whose
values ARE this node's children).

`python manage.py load_catalog` reconciles those fixtures back into the DB:
base = sidecar hashes, theirs = files, ours = live DB. Fast-forwards apply;
both-sides-changed records **abort per-record by default** (report + non-zero
exit; override with `--on-conflict fixture-wins|db-wins`); removals from the
fixture **soft-delete** by default (`--deletions hard|ignore` to change; hard
refuses per-record when the treenode/FK cascade would silently take down live
children or still-linked categories); DB-only drift warns and is kept, except
under `fixture-wins`, which reverts it (0.18.0 — the delete half of db-only
drift already resurrected from canon under that flag, and a flag that meant
"the fixture wins, unless the DB got there first" never converged: a record
the fixture does not change again stays classified `db_only` forever, so
re-running the load could not repair it). All writes go through `save()`/`full_clean()`
(never bulk/`.update()` — H-2), under a `select_for_update` catalog lock (M-5),
and a re-run on materialized fixtures is zero saves / zero events. Engine:
`catalog_load.py`.

**A feature-slug rename is REFUSED by default (0.21.0).** A feature's `slug` is
not a label: it is the key every listing files its answer under
(`stapel_listings.Listing.features_draft` is `{slug: value}`), so renaming one
here and nowhere else strands every stored answer under a key the schema no
longer knows. The loader now detects a rename — a feature under the same
category whose identity (source id, else `name`) is unchanged while its slug
moves — names it in the dry run and in the apply (`feature renames: N (old →
new …)`), and by default keeps the live slug and reports the record as
`rename_blocked`. `--rename-features` performs it and hands the other half of
the migration to the comm Function named by `FEATURE_RENAME_HOOK` (default
`listings.rename_feature_keys` when stapel-listings is installed), once per
category, printing the counts it answers. With no hook reachable the renames
stay blocked unless `--no-hook` is ALSO passed — the explicit statement that no
listings stand behind this catalogue. Anything short of a one-to-one identity
match is reported and applied as neither: a wrong rename writes sellers'
answers into the wrong field.

**A feature's IDENTITY is refused by default (0.22.2).** What a field ASKS —
its `config.type` and the `optionsRef` (vocabulary + level) it reads its terms
from — is not one more field of it: every stored answer keys into the current
question, so moving it empties the facet, the AI fill and the links that read
it. A stand plan said `features: updated 2` / `~ make` for a fixture about to
move a live feature onto another vocabulary; a `~` line is how a description
typo and a vocabulary swap both looked. A matched feature whose identity the
FIXTURE moves is now refused — never written, named under
`feature identity changes REFUSED: N` (one `slug: vocabulary 'a' → 'b', level
'x' → 'y'` per feature) and counted in `Report.failed`, so the run exits
non-zero. `--allow-feature-identity-change` performs it and lists it under
`… APPLIED`. **Per-category OVERRIDE rows are covered too (0.22.3)** — that is
where a real catalogue keeps the question (the client's car brand is an
override two levels under the root, on another vocabulary), and a swap there
never touches `features.json`. Same heading, one `category/feature` line each;
a refused entry is reverted to what the category asks today (the live entry, or
a bare reference where there is no override yet) before the record is planned,
so the rest of it still applies and the sidecar records a state nobody
disputes. Narrow on purpose: the comparison is against the LIVE row, and a
DB-side drift the fixture never moved (`db_only` under `fixture-wins`) is NOT
refused — that path exists to restore canon (0.18.0). A `--dry-run` feature
line now also names the field set it would write (`~ make (config.optionsRef,
mandatory, name)`), `config` broken out by sub-key: a count is not a report.

**A slug is an address: `--keep-slugs` (0.22.1).** When a producer changes how
it derives slugs, every record in the file is re-keyed at once — one live
catalogue's re-import matched 3423 of 3444 rows by `external_id` and planned a
slug move on each, `updated 3437 … (of which renamed 3423)`. Moving 3423 public
addresses is the owner's decision; the 506 axis labels, the authored
`children_as` and the new links in the same file are not, and they were stuck
behind it. `--keep-slugs` loads the content without moving the addresses: a
CATEGORY matched by `(external_source, external_id)` whose fixture slug differs
keeps its live slug and takes every other field. The fixture is re-keyed onto
the live slugs before anything is planned (`parent_slug` edges included), so
the diff, the sidecar and the tree stay keyed as the DB already is. Rows
matched by slug are unaffected. What was held is named under its own heading —
`slug renames HELD (--keep-slugs): N`, one `live ← fixture (external_id …)` per
row — and never counted as `renamed`; a `links.json` end addressed by a fixture
slug alone is translated through the same identity match, and two records
landing on one live slug are refused per record rather than guessed. A held
rename is **not** recorded as applied: the sidecar records the content sync
that happened, and the next run without the switch plans the rename again. So
"content now, addresses later" is one flag, and the address move stays a
separate deliberate run. FEATURE slugs are not covered — a feature slug is the
key every listing files its answer under, and its rename has
`--rename-features`.

**The load CONVERGES (0.20.2).** The sidecar records, per natural key, the
PAIR of hashes the last successful sync established — the fixture hash that
was applied and the DB hash that apply produced — and the diff asks *which
side moved since that sync*, not *which two hashes look alike*. So a record
whose applied row cannot hash equal to its fixture record (the DB legitimately
holds a state the fixture shape cannot spell) is `skipped` on the next pass
instead of being re-planned `updated` forever. Recording the DB hash alone is
what left 303 of 3444 categories on a live catalogue re-planned on every pass,
converging never, while the apply itself wrote nothing (the dirty guard held):
the fixture side was compared, pass after pass, against a number it could not
reach. The 3-way diff is unblunted — a DB-side edit moves the DB half and is
still `db_only`/`conflict` — and a record that lands not-equal is reported
once as `residual` (applied, but an export would write something else), never
silently absorbed. A pre-0.20.2 sidecar (bare string per key = the DB hash) is
read as both halves and upgrades itself on the first load that touches the
key; `STATE_VERSION` is 5 so an older loader refuses a pair loudly.

**A fixture does not erase what it does not state (0.20.3).** An optional
category scalar a record leaves out — `children_as`, `children_axis_label`,
`comment`, `external_id`, `external_source`, `translatable` — keeps the live
value; only an explicit key clears a column, `""` and `auto` included. The
export writes the first three **only when set**, so "absent" is a shape canon
itself produces, and applying it as `""` is how a full `fixture-wins` reload
blanked every axis caption `derive_children_as --apply` had just written (the
one chip row that kept its caption kept it because that record happened to
spell it out). An unsaid key is also hashed as the value it keeps, so it
produces no `updated` row and no db-only drift — the same standing the
curation keys have had since 0.15.0, granted for the same reason and only
while the fixture stays silent. The load prints how many live values it kept.

One shape that used to produce that state is now simply correct: an override's
`name` is exported **only when it differs from its root's**, so an absent one
means "the root's" — and the loader now writes it that way (a clone left with
a label its root has since dropped is pulled back), while the fixture side is
hashed by the same rule (an entry that restates the root's own label says
nothing extra). That is 112 of the 303 above, each of them also showing a
seller a label canon had already retired. `--seed-if-empty` is the bootstrap idiom (full load on an
empty catalog, no-op otherwise — "empty" ignores `is_test` rows: a DB holding
only test/scratch data still seeds the canon); `--dry-run` prints the full
classification without writing. After a successful load the sidecar is
rewritten to the applied state. The report also carries three
duplicate/dead-end diagnostics (0.13.0): a db-only row whose PARENT the
fixture owns is re-graded from the generic `db_new` to `db_new_in_canon`
(duplicate-shaped — a hand row parked between imported canon siblings),
`name_collision` warns when two live, active siblings share a case-folded
name (what a seller sees as one option offered twice), and
`report.dead_end_leaves` lists the active leaves that type nothing after the
load (the `catalog_health` gate's finding, echoed at import time). All three
warn without failing the load. A `--dry-run` additionally reports, as an
ERROR, every per-category override whose `config.type` contradicts the type
its root feature will hold once the plan is applied (0.18.0): the model
refuses such a child, so the apply would fail on exactly those records — and
a plan that predicted a clean load and then failed is a gate that proves
nothing.

`python manage.py catalog_health` is the standing gate on dead ends: it lists
every ACTIVE, non-deleted leaf category with zero features (own + inherited,
resolved with `Category.get_all_features` — the same logic the product
renders with) and exits non-zero when any exist. No escape flag: attach a
feature, deactivate the leaf, or merge it. A stale-link removal that leaves an override
row (`tn_parent` set) linked to zero categories soft-deletes it — an override
has no natural key of its own, so an unreferenced one would otherwise be
invisible to every future export/load and leak forever; `export_catalog`
separately warns (stdout only, no write) if it finds one left behind by
something other than `load_catalog` (e.g. an editor action).

- **Natural keys, not pks.** `Category.slug` (globally unique) and root
  `Feature.slug` (unique among roots). A category feature list entry is either
  a bare `{"slug": …}` reference to a shared root feature, or an inline
  override (`{"slug", "config", "mandatory", "show_as_badge", "show_at_title",
  "visibility", "translate", "rules", "description", "example", "default",
  "hints", "group"}`) when the linked row is a tree override (`tn_parent`
  set).
  Category records carry `external_id` + `external_source` (the id in the
  catalogue they were imported from, and which catalogue that is) — *not* a
  natural key: the fixtures still address categories by slug. It IS the
  **re-import identity**, see below.
  Override rows get **no** invented natural key — every referencing category
  inlines its config independently (no dedup/owner heuristic; §2).
- **Re-imports key on source identity, not on the slug.** An imported
  category's slug is derived from the source catalogue's node path, so the
  source renaming a node moves the slug while the node stays the same node.
  `load_catalog` therefore resolves a fixture row to a live row by
  `(external_source, external_id)` **first**, and only falls back to `slug`
  for rows carrying no external id (hand-seeded ones, which have no other
  key). A matched row is updated in place — name, parent, features, flags and
  the slug, which is what the rename *is* — so a re-sync never leaves a
  duplicate beside the row that holds the listings. The pair, not the bare id:
  two source catalogues numbering from 1 would otherwise collapse onto each
  other's rows; `external_source` is blank for a single-source catalog and for
  every row written before the field existed, so it degrades to plain
  `external_id` matching there. The plan (`--dry-run`) reports a rename as
  `» slug 'a' → 'b' (external_id 'X')` — an update, never an add + a remove —
  and refuses, loudly and per record, three things it must not guess: two live
  rows claiming one source id, a rename whose target slug is held by a row
  this import does not move (identity wins the match, so the *rename* is what
  gives way — the other row is never clobbered), and a cycle of renames. A
  chain (`a→b` while `b→c`) is not a refusal: the holder is sequenced first
  and both land in one run. `--keep-slugs` (0.22.1) performs none of them: the
  live slug stands, every other field is applied, and the rename is reported
  as HELD.
- **`is_test` is an export filter, transitively.** A test category or feature,
  and any `CategoryFeature` link touching one, are excluded. `is_test` is
  admin-editable and filterable but is **not** in the public API serializers or
  the `categories.features` contract — do not add it there; it is not a
  runtime-visibility gate (§5).
- **Byte-stable.** Sorted keys, `indent=2`, `ensure_ascii=False`, trailing
  newline; no timestamps/UUIDs in bodies (provenance lives in the git commit).
  Identical DB state ⇒ byte-identical files — the same contract as
  `dump_translations` / codegen artifacts.
- **The sidecar carries a version** (`catalog_fixtures.STATE_VERSION`, 5 since
  0.20.2; `SUPPORTED_STATE_VERSIONS` says which ones a load still reads).
  Bump it whenever a stored content-hash stops meaning what it meant —
  a record gaining a key invalidates every hash a previous export wrote, and a
  loader reading that base without the bump would classify the whole catalog as
  conflicted instead of saying so.
- Flags: `--dry-run` (report, write nothing), `--include-test` (local debug
  dump only — requires an explicit `--out`, never clobbers the canonical
  fixtures), `--force` (ignore the revision pre-filter).
- The canonical-JSON + content-hash helpers live in `catalog_fixtures.py`
  (shared with CAT-2's loader). Do not fork a second byte-stable dumper.

## Anti-patterns

- **Don't re-implement attribute validation or types** — import from
  stapel-attributes. A `feature_types` module here is a bug.
- **Don't fork to change behavior** — every knob above is a seam.
- **Don't import other stapel modules** — cross-module communication is comm
  (Actions/Functions) by string name only. `categories.features` exists so
  listings never imports this package.
- **Don't reintroduce a second `class Meta`** on a model — it silently shadows
  the first (the exact bug fixed in 0.1.0).
- **Don't bypass the settings namespace** with `os.getenv` at import time.
- **Don't leak `is_test` into runtime read paths** — it is an `export_catalog`
  filter (and an admin marker), not a visibility gate. Keep it out of the
  public serializers and the `categories.features` contract.
- **Don't emit outside the mutation's transaction, and never swallow an emit
  failure** — a committed category without its `category.changed` event
  strands every downstream `categories.features` cache. Mutation+emit go
  through `stapel_core.comm.mutate_and_emit()`; CI and the git hooks gate
  this with `python -m stapel_core.lint.emit_check .`.

## App-layer override vs upstream contribution — rule of thumb

**App-layer** (host project, no fork) if the change fits a seam above: a
settings key, a viewset subclass + URL remount, a `category.changed` subscriber,
a new attribute type registered in stapel-attributes, a custom
`DISPLAY_TRANSLATOR`.

**Upstream contribution** if it needs new model fields/migrations, a new
endpoint, a new settings key/seam, a new feature-editor action, or a changed
committed schema.

Litmus test: if you'd have to monkeypatch or edit code inside
`stapel_categories/` — it's upstream. If a setting, subclass, receiver or comm
call gets you there — it's app-layer.

## Upgrading to 0.26.0 (icon claims)

0.25.x never claimed icons, so the CDN reaped every icon uploaded through it
48 h after upload; existing rows may hold refs the CDN no longer, or does not
yet, know are in use. Migration `0012` re-types the three columns and runs no
DDL (`sqlmigrate` is `-- (no-op)` on PostgreSQL). On a host that runs the CDN:

1. Pause the CDN sweep (`sweep_unclaimed` task / beat entry).
2. Deploy 0.26.0 (`stapel-core>=0.105.0`; tests need `stapel-cdn>=0.33.0`) and migrate.
3. `python manage.py cdn_claims_sync` re-asserts every claim from the rows
   (additive, idempotent). Run it twice: the second run reports `added: 0`.
4. Restore the sweep.

An icon whose upload was already reaped cannot be restored; re-upload it.
A host that wrote an icon column with a bare `.update()` switches to
`claims.update(queryset, ...)`. The keys are part of the contract; a test pins them.

## Tests

`tests/test_cdn_claims.py` runs the real CDN sweep a TTL plus an hour ahead
(`stapel_cdn.testing.sweep_survival`) over category and feature icons written
by `save()`, the fixture loader and `claims.update`. The suite installs
`stapel_cdn` (test extra) and `pyproject.toml` sets `cdn_claim_proof = "require"`.
