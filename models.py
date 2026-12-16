"""Models for stapel-categories.

The category tree (django-treenode) plus a parallel ``Feature`` tree whose
``config`` JSONField is a polymorphic, typed-attribute config *validated by
stapel-attributes* — this module owns the tree structure, inheritance and
the M2M ordering; the attribute engine (types, config/DTO/DAO validation,
polymorphic serializers) lives in stapel-attributes and is imported, never
re-implemented.

House rules (docs/library-standard.md §3.8): revision tracking via
stapel-core ``RevisionMixin``; index names <= 30 chars. Icons are
``CdnRefField`` columns (stapel-core): a hash ref uploaded through stapel-cdn
is claimed by the model, anything else (a named asset, a URL) is ignored.

Provenance: ported from the legacy catalog's ``categories/models.py``. Fixed
while porting: the latent ``Category.Meta`` bug where a second ``class
Meta`` shadowed the first, silently dropping the ``revision`` index — the
two are now merged into one Meta.
"""
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Case, IntegerField, Q, When
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _
from treenode.models import TreeNodeModel

from stapel_core.comm import mutate_and_emit
from stapel_core.django.cdn import CdnClaim, CdnRefField
from stapel_core.django.models import RevisionMixin

from .translation import cache_feature_translation, translate, translate_feature
from .validators import validate_features


#: Keys a ``hints`` entry may carry — the canon's ``$defs.Hint``.
HINT_KEYS = ("title", "content")


#: ``Category.children_as`` — "nobody has decided; let derivation answer".
CHILDREN_AS_AUTO = "auto"
#: The children are real subcategories: render them as a tile grid.
CHILDREN_AS_TILES = "tiles"
#: The children partition ONE attribute template (new/used, buy/sell/rent,
#: boys/girls): render a chip row on the parent's own feed page.
CHILDREN_AS_CHIPS = "chips"
#: Browsing SKIPS this node: its children appear where it would, and its own
#: page is its parent's. An import wrapper («Предложение услуг» between a root
#: and the 34 groups that are the real level) and any level a catalogue keeps
#: for placement but nobody browses. AUTHORED only — derivation never emits it,
#: because "this level is not worth a page" is an editorial judgement about a
#: particular catalogue and no signal on the tree can stand in for it.
CHILDREN_AS_TRANSPARENT = "transparent"

#: What DERIVATION may cache — the two answers ``derive_children_as`` computes.
CHILDREN_AS_DERIVED_CHOICES = (
    (CHILDREN_AS_TILES, "Tiles"),
    (CHILDREN_AS_CHIPS, "Chips"),
)
#: What a READER can be told. ``auto`` never crosses the API boundary.
CHILDREN_AS_RESOLVED_CHOICES = CHILDREN_AS_DERIVED_CHOICES + (
    (CHILDREN_AS_TRANSPARENT, "Transparent (browsing skips this level)"),
)
#: The same set as plain values — what :func:`resolve_children_as` may answer,
#: and therefore what an authored value has to be to win outright.
CHILDREN_AS_RESOLVED_VALUES = tuple(
    value for value, _ in CHILDREN_AS_RESOLVED_CHOICES
)
#: What an OPERATOR may author, ``auto`` included.
CHILDREN_AS_AUTHORED_CHOICES = (
    (CHILDREN_AS_AUTO, "Auto (derive)"),
) + CHILDREN_AS_RESOLVED_CHOICES


def resolve_children_as(
    authored: str, derived: str, has_children: bool
) -> str | None:
    """The value a reader is served, from three plain column reads.

    ONE definition, so the serializer, the tree endpoint and the derivation
    report cannot disagree about what a row means:

    * a childless node presents no children, so the answer is ``None`` — the
      key is still emitted, as ``null``, rather than omitted: a client that
      switches on it reads one shape for every node, and an absent key and a
      null one are the same branch anyway;
    * an authored ``tiles``/``chips``/``transparent`` wins outright and is
      served verbatim (:data:`CHILDREN_AS_RESOLVED_VALUES`);
    * ``auto`` falls through to the derivation cache;
    * an ``auto`` row nobody has derived yet answers ``tiles``. That is the
      conservative half of the pair: tiles show every child as its own
      destination, so the worst case is an extra click, where a wrong
      ``chips`` hides a branch behind a filter nobody looks at.

    "Childless" is what a READER can see (``Category.live_children``), not
    treenode's ``tn_children_count`` — that column counts soft-deleted and
    retired rows too, and a node whose every child is deleted is a leaf to
    everyone who can ask. It is still not "how many children THIS read chose
    to send": a depth-capped tree read says how the level it did not send
    would be drawn. A childless
    node authored ``transparent`` still answers ``None``: with no children
    there is nothing to show in its place, so the honest answer is the leaf's.
    """
    if not has_children:
        return None
    if authored in CHILDREN_AS_RESOLVED_VALUES:
        return authored
    return derived or CHILDREN_AS_TILES


def _validate_hints(hints) -> None:
    """Reject anything that is not ``[{"title": str, "content": str}, ...]``."""
    if not isinstance(hints, list):
        raise ValidationError({"hints": _("Hints must be a list")})
    for index, hint in enumerate(hints):
        if not isinstance(hint, dict):
            raise ValidationError({"hints": _("Hint %(index)d must be an object") % {"index": index}})
        if set(hint) != set(HINT_KEYS):
            raise ValidationError(
                {"hints": _("Hint %(index)d must have exactly 'title' and 'content'") % {"index": index}}
            )
        for key in HINT_KEYS:
            if not isinstance(hint[key], str):
                raise ValidationError(
                    {"hints": _("Hint %(index)d '%(key)s' must be a string") % {"index": index, "key": key}}
                )


class Feature(RevisionMixin, TreeNodeModel):
    """Polymorphic feature with a typed ``config``.

    The ``config`` JSONField carries a ``type`` discriminator; its shape is
    validated by stapel-attributes' open type registry (int, float, string,
    bool, hex_color, select, header, … and any host-registered type). This
    model does not enumerate or validate types itself — it delegates.
    """

    treenode_display_field = "display_name"

    name = models.CharField(max_length=200)
    slug = models.CharField(max_length=100, default="", blank=True)
    # CDN icon reference (a hash ref is claimed; a named asset such as
    # "feature-icons/color" is ignored by the field).
    icon = CdnRefField(max_length=255, blank=True, default="")
    comment = models.CharField(max_length=200, blank=True)

    # Polymorphic config — type-specific configuration with a 'type'
    # discriminator. Shape validated by stapel-attributes. UI fields
    # (prefix, postfix, postfix1000, placeholder) live inside config.
    config = models.JSONField(
        default=dict,
        blank=True,
        help_text="Type-specific configuration. Must include 'type'. Validated by stapel-attributes.",
    )

    mandatory = models.BooleanField(default=False)
    show_as_badge = models.BooleanField(default=False)
    show_at_title = models.BooleanField(default=False)

    class Visibility(models.TextChoices):
        """Mirrors ``stapel_attributes.visibility.VISIBILITIES``.

        Spelled as a ``TextChoices`` (like :class:`TranslateMode`) so the admin
        renders labels and the migration state is stable; the mirror is pinned
        by a test rather than by building the choices at import time, because
        a silently reordered/renamed upstream constant must fail loudly here.
        """

        PUBLIC = "public", "Public — anyone may read the value"
        OWNER = "owner", "Owner (and staff)"
        STAFF = "staff", "Staff only"

    # WHICH AUDIENCE MAY READ A STORED VALUE — a disclosure decision, not a
    # display flag. Orthogonal to ``mandatory``: a non-public feature is still
    # required, still validated, still stored, still moderated and still
    # editable by its owner; it is only never handed to a reader who is not
    # entitled to it. Attributes that IDENTIFY a specific physical unit (VIN,
    # IMEI, a serial or a registry number) belong here — publishing one lets a
    # stranger act as that unit's owner. Enforcement is downstream (the
    # projection stamps the value, stapel-listings redacts on read); this model
    # is where the decision is recorded. See stapel-attributes
    # ``docs/visibility.md``.
    visibility = models.CharField(
        max_length=10,
        choices=Visibility.choices,
        default=Visibility.PUBLIC,
        help_text=(
            "Who may READ a stored value: 'public' = anyone (the default), "
            "'owner' = the object's owner and staff, 'staff' = staff only. "
            "The value is still required, validated and stored either way. "
            "A non-public feature is never a title and never a badge."
        ),
    )

    # Conditional rules over sibling values — a sibling of ``mandatory``, never
    # part of ``config``: a rule is type-independent, while ``config`` is parsed
    # by the per-type serializer. Grammar and evaluator live in
    # stapel-attributes (``rules.py``); this model only stores and validates.
    rules = models.JSONField(
        default=list,
        blank=True,
        help_text="Conditional rules (closed grammar). Validated by stapel-attributes.",
    )

    # Form metadata. Each value is a translation key or a literal, resolved the
    # same way ``name`` is. None of it ever reaches a stored listing value.
    description = models.TextField(
        blank=True, default="", help_text="Help text under the field; translation key or literal."
    )
    example = models.CharField(
        max_length=255, blank=True, default="",
        help_text="Placeholder text; translation key or literal.",
    )
    default = models.JSONField(
        null=True, blank=True,
        help_text="Initial form value in DTO 'value' shape (for a select, a list of option codes).",
    )
    hints = models.JSONField(
        default=list, blank=True,
        help_text="Notices rendered with the field: [{\"title\": ..., \"content\": ...}].",
    )
    group = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Form section; sections order by first appearance.",
    )

    # WHICH CLASSIFIED AXIS THIS FEATURE IS — two columns, for the reason
    # `Category.children_as` needs two: the question has an AUTHORED answer
    # and a DERIVED one, and one column cannot hold both without the
    # derivation refusing to touch its own output on the next run.
    #
    # * ``axis_role`` is authored — by the catalogue fixture, the admin, or
    #   ``set_axis_role``. Blank means "nobody has decided", and a fixture
    #   that does not MENTION the key leaves it as it is (only an explicit
    #   null under ``load_catalog --clear-axis-role`` erases one).
    # * ``axis_role_derived`` is ``load_catalog``'s cache, filled from the
    #   slug rule table in :mod:`stapel_categories.axis_roles` — resolved by
    #   precedence where a leaf offers several candidates for one role, and
    #   blanked where two of EQUAL precedence claim it.
    #
    # Readers never see either raw value — they see
    # :attr:`resolved_axis_role`, a plain column read.
    #
    # The vocabulary is stapel-attributes' (``stapel_attributes.axis``),
    # mirrored as TextChoices like :class:`Visibility` so the admin renders
    # labels and the migration state is stable; the mirror is pinned by a
    # test rather than built at import time, so a silently reordered or
    # renamed upstream constant fails loudly here.
    class AxisRole(models.TextChoices):
        """Mirrors ``stapel_attributes.axis.AXIS_ROLES``, in descent order."""

        MAKE = "make", "Make (brand / vendor / manufacturer)"
        MODEL = "model", "Model"
        GENERATION = "generation", "Generation"
        YEAR = "year", "Year of manufacture"
        MILEAGE = "mileage", "Mileage"

    axis_role = models.CharField(
        max_length=16,
        blank=True,
        default="",
        choices=AxisRole.choices,
        help_text=(
            "Which classified axis this feature IS, when it is one: `make`, "
            "`model`, `generation`, `year`, `mileage`. Blank (the default) "
            "for the overwhelming majority of features, which describe an "
            "object rather than organise it. An authored value wins over "
            "the loader's derivation."
        ),
    )
    axis_role_derived = models.CharField(
        max_length=16,
        blank=True,
        default="",
        choices=AxisRole.choices,
        editable=False,
        help_text=(
            "Cache of `load_catalog`'s slug-table derivation. Read only when "
            "`axis_role` is blank; never overwrites an authored value."
        ),
    )

    class TranslateMode(models.TextChoices):
        ALL = "all", "All (title + options)"
        TITLE = "title", "Title only"
        NONE = "none", "None"

    translate = models.CharField(
        max_length=10,
        choices=TranslateMode.choices,
        default=TranslateMode.ALL,
        help_text="What to translate: 'all' = title + options, 'title' = title only, 'none' = nothing",
    )

    # Marks a row as test/scratch data. Excluded from ``export_catalog`` (and,
    # transitively, from any CategoryFeature link touching it) so test data
    # never ships as a committed catalog fixture. Not a runtime-visibility gate
    # (see docs/catalog-fixtures-sync.md §5) — only export filters on it.
    is_test = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Test/scratch data — excluded from export_catalog fixtures.",
    )

    @property
    def display_name(self):
        return translate_feature(self)

    @property
    def feature_type(self) -> str:
        """Get the feature type from config."""
        return self.config.get("type", "string")

    def __str__(self):
        return self.display_name

    # Frozen claim key `categories/feature/<pk>`. A soft-deleted or retired
    # row keeps its icon (an operator can restore it); a hard delete releases.
    cdn_claim = CdnClaim(
        service="categories", entity_type="feature",
        proof="tests/test_cdn_claims.py::test_feature_icon_survives_sweep",
    )

    class Meta(TreeNodeModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["slug"],
                condition=Q(tn_parent__isnull=True) & ~Q(slug=""),
                name="categories_feature_root_slug_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["revision"], name="cat_feature_revision_idx"),
        ]

    def coerce_visibility(self) -> None:
        """Normalize ``visibility`` and silence the display flags it contradicts.

        A hidden value is never a title and never a badge, so the two flags are
        forced off rather than left to contradict the disclosure decision.
        ``FeatureDef.__post_init__`` does the same downstream — doing it HERE
        as well means the admin, the feature editor and the catalog loader
        cannot store a row that claims a hidden field is a title, so the
        contradiction never has to be resolved by whoever reads it next.

        An unrecognized visibility raises rather than downgrading: a typo like
        ``"private"`` must not quietly publish a VIN.
        """
        from stapel_attributes.visibility import PUBLIC, normalize_visibility

        self.visibility = normalize_visibility(self.visibility)
        if self.visibility != PUBLIC:
            self.show_at_title = False
            self.show_as_badge = False

    def coerce_axis_role(self) -> None:
        """Normalize the authored axis role; raise on a value outside the canon.

        The column stores ``""`` for "no axis" while the canon spells it
        ``None``, so the two blanks are translated here in one place. An
        unrecognized role raises rather than blanking: a catalogue that meant
        ``make`` and wrote ``manufacturer`` must not end up storing a feature
        that quietly claims no axis at all — which is the exact failure
        ``axis_role`` exists to end.
        """
        from stapel_attributes.axis import normalize_axis_role

        self.axis_role = normalize_axis_role(self.axis_role) or ""

    @property
    def resolved_axis_role(self):
        """The axis role a reader is served, or ``None``.

        Authored wins outright; a blank one falls through to the loader's
        derivation cache; blank in both is ``None`` — "this feature is not an
        axis, or nobody has said it is", which a consumer treats the same way.
        """
        return (self.axis_role or self.axis_role_derived) or None

    def clean(self):
        """Validate the feature configuration and rules via stapel-attributes."""
        from stapel_attributes import validate_feature_config
        from stapel_attributes.rules import parse_rules

        try:
            self.coerce_visibility()
        except ValueError as e:
            raise ValidationError({"visibility": str(e)})

        try:
            self.coerce_axis_role()
        except ValueError as e:
            raise ValidationError({"axis_role": str(e)})

        if not self.config:
            self.config = {}

        if "type" not in self.config:
            raise ValidationError({"config": "Config must include 'type' field"})

        try:
            validate_feature_config(self.config)
        except (ValidationError, ValueError) as e:
            raise ValidationError({"config": str(e)})

        if self.rules is None:
            self.rules = []
        try:
            parse_rules(self.rules)
        except ValidationError as e:
            raise ValidationError({"rules": e.messages})

        if self.hints is None:
            self.hints = []
        _validate_hints(self.hints)

        # Slug rules
        slug = (self.slug or "").strip()
        self.slug = slug
        parent = getattr(self, "tn_parent", None)

        if parent:
            # Child must inherit slug and type
            parent_slug = (parent.slug or "").strip()
            if parent_slug:
                if slug and slug != parent_slug:
                    raise ValidationError({"slug": _("Child slug must match parent slug")})
                self.slug = parent_slug
            else:
                if slug:
                    raise ValidationError(
                        {"slug": _("Parent slug is empty; child slug must be empty or match parent")}
                    )
                self.slug = parent_slug

            parent_type = parent.config.get("type") if parent.config else None
            child_type = self.config.get("type") if isinstance(self.config, dict) else None
            if parent_type and child_type and parent_type != child_type:
                raise ValidationError({"config": _("Child config.type must match parent config.type")})
        else:
            # Root feature: slug required and unique among roots
            if not slug:
                raise ValidationError({"slug": _("Slug is required for root features")})
            exists = (
                Feature.objects.filter(tn_parent__isnull=True, slug=slug)
                .exclude(pk=self.pk)
                .exists()
            )
            if exists:
                raise ValidationError({"slug": _("Slug must be unique among root features")})

    def save(self, *args, **kwargs):
        # Not only in clean(): save() is the path the feature editor, the
        # catalog loader and every fixture take, and none of them calls
        # full_clean(). A row that says "hidden" and "show at title" must not
        # reach the table at all — an UnknownVisibility here is deliberate,
        # a refused write beats a published identifier.
        self.coerce_visibility()
        # Same reasoning, weaker stakes: a role outside the canon is a typo,
        # and a stored typo is a feature that silently claims no axis.
        self.coerce_axis_role()
        # The feature write and the category.changed fanout emitted by the
        # post_save receiver (emit_category_changed_on_feature_save) commit
        # as ONE transaction — a feature edit is never committed without its
        # cache-invalidation events, nor vice versa (outbox atomicity).
        with mutate_and_emit():
            super().save(*args, **kwargs)
        cache_feature_translation(self)

    def get_config_with_defaults(self) -> dict:
        """Full config with defaults from the feature type (via attributes)."""
        from stapel_attributes import get_feature_type

        try:
            feature_type = get_feature_type(self.feature_type)
            defaults = feature_type.get_default_config()
            return {**defaults, **self.config}
        except ValueError:
            return self.config


class Category(RevisionMixin, TreeNodeModel):
    """Category tree node with an ordered M2M to :class:`Feature`.

    Features define the characteristics settable for listings in this
    category. Categories inherit features from ancestors through the tree.
    Supports revision-based synchronization via ``RevisionMixin``.
    """

    treenode_display_field = "slug"
    name = models.CharField(max_length=255)
    # 255, not 100: a catalogue that spells every node as
    # ``<parent-slug>-<own-slug>`` (one flat segment, so a URL carries its
    # whole ancestry) reaches ~210 characters seven levels down. The slug is
    # still one path segment and still globally unique; only the budget grew.
    slug = models.CharField(max_length=255, unique=True, db_index=True)
    # Identifier this category carries in the source it was imported from
    # (e.g. a source tree node id). Opaque, and NOT unique on its own — two
    # source catalogues may hand out the same id — so the importer's identity
    # is the PAIR (external_source, external_id), see ``external_source``.
    #
    # It is not the fixture's addressing key either: the files still address
    # categories by ``slug`` (`parent_slug` edges, sidecar keys). It IS the
    # re-import identity: ``load_catalog`` matches a fixture row carrying an
    # external identity against the live row with the same identity BEFORE it
    # falls back to the slug, so a source-side rename (which moves the
    # path-derived slug) updates the row in place instead of creating a
    # duplicate next to it.
    external_id = models.CharField(
        max_length=64, blank=True, default="", db_index=True,
        help_text="Identifier in the source catalogue this category was imported from.",
    )
    # Which catalogue ``external_id`` belongs to (e.g. "partner-feed"). Blank means
    # "the deployment's only import source" — the value every row written
    # before this field existed carries, and the value a fixture that omits
    # the key matches against, so a single-source catalog never has to set it.
    external_source = models.CharField(
        max_length=32, blank=True, default="",
        help_text="Source catalogue `external_id` belongs to (blank = the single/default source).",
    )
    comment = models.CharField(
        max_length=255, blank=True, default="", help_text="Comment for translators"
    )
    draft = models.TextField(blank=True, default="")

    # CDN icon references (hash refs are claimed; named assets are ignored).
    catalog_icon = CdnRefField(
        max_length=255, blank=True, default="",
        help_text="CDN catalog icon reference (opaque string, e.g. catalog/asset-name)",
    )
    carousel_icon = CdnRefField(
        max_length=255, blank=True, default="",
        help_text="CDN carousel icon reference (opaque string, e.g. carousel/asset-name)",
    )

    # How a storefront presents this node's CHILDREN. Two columns, because
    # the question has two independent answers and collapsing them loses one:
    #
    # * ``children_as`` is the AUTHORED intent. ``auto`` (the default) means
    #   "nobody has decided"; ``tiles``/``chips``/``transparent`` mean an
    #   operator has, and derivation must never overwrite that.
    #   ``transparent`` is authorable ONLY — it is a judgement about a level
    #   nobody should have to browse, which no signal on the tree can make.
    # * ``children_as_derived`` is the derivation's CACHE, written only by
    #   ``derive_children_as --apply``. Blank means "not derived yet".
    #
    # One column cannot hold both: writing a derived value into
    # ``children_as`` makes it indistinguishable from an authored one, so the
    # next run would refuse to touch its own output and the command would be
    # a one-shot rather than the re-runnable step the catalogue import needs.
    #
    # Readers never see either raw value — they see
    # :attr:`resolved_children_as`, which is a plain column read (no query,
    # no per-row work, so a list of N rows costs what it cost before).
    children_as = models.CharField(
        max_length=16,
        choices=CHILDREN_AS_AUTHORED_CHOICES,
        default=CHILDREN_AS_AUTO,
        help_text=(
            "Authored presentation of this category's children: `auto` "
            "(derive), `tiles` (real subcategories), `chips` (a partition "
            "of one attribute template) or `transparent` (browsing skips "
            "this node — its children appear where it would). An authored "
            "value wins over derivation."
        ),
    )
    children_as_derived = models.CharField(
        max_length=8,
        blank=True,
        default="",
        choices=CHILDREN_AS_DERIVED_CHOICES,
        editable=False,
        help_text=(
            "Cache of `derive_children_as --apply`. Read only when "
            "`children_as` is `auto`; never overwrites an authored value."
        ),
    )

    # The NAME of the axis a chip row splits on — «Тип автомобиля» over
    # Все | С пробегом | Новые. It belongs to the PARENT because that is
    # where the row is drawn and because the axis is a fact about the set,
    # not about any one child: no chip can name it without the others.
    #
    # One column, not the two `children_as` needs: this is free text, and a
    # derived default is recognizable as one (it is a key from
    # `derive_children_as`'s own table), so the command can improve its own
    # answer on a re-run without a cache column to tell them apart. Empty
    # means nobody has named the axis — a storefront draws the chips with no
    # caption, which is what every catalogue does today.
    #
    # Translatable exactly like `name`: this module stores a KEY and the
    # reader resolves it (the `DISPLAY_TRANSLATOR` seam), so a fleet that
    # ships one catalogue in several languages captions the row in each.
    children_axis_label = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Name of the axis this category's children split on (e.g. a key "
            "rendering as 'Condition' over New | Used). Translation key, "
            "like `name`. Empty means the chip row is drawn uncaptioned."
        ),
    )

    # The external TAG of the axis field, next to the human caption above.
    #
    # The caption alone cannot carry the "path <-> field" symmetry: where a
    # catalogue splits the tree on a field (a branch per value) the axis is a
    # level, and where the same catalogue does not split it the SAME field
    # rides on the leaves as an ordinary Feature with a two-value option set.
    # A storefront has to draw one chip row in both cases, and without the tag
    # there is nowhere to store the fact that the level and the field are the
    # same question. Blank means nobody named the tag — every row before this
    # field existed, and every branch whose source dump did not say.
    children_axis_tag = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "External tag of the field whose values this category's children "
            "enumerate (e.g. `operation_type`). Not a translation key — the "
            "source catalogue's own identifier, so the same tag can be "
            "recognised where it rides a leaf as an ordinary feature."
        ),
    )

    # A level DERIVED from one of this node's own features instead of stored
    # as rows. A branch whose children would be the 400 values of a `brand`
    # field is 400 rows that carry nothing but a name already in the field's
    # option set, and every one of them is a second place that name can be
    # wrong. With this set, the tree endpoint and the children listing answer
    # with the option set itself — virtual children, no ids, no slugs, nothing
    # written — and each one addresses the filter this node already has.
    #
    # Blank (the default) is today's behaviour: real children only.
    children_expand_by = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text=(
            "Slug of one of this category's features whose closed value set "
            "IS this category's children. The reads answer with virtual "
            "children (a `{feature: value}` filter each), and nothing is "
            "written to the table. A category with real children cannot "
            "carry this."
        ),
    )

    carousel_enabled = models.BooleanField(
        default=False, help_text="Whether this category appears in the carousel"
    )
    active = models.BooleanField(default=True, help_text="Whether this category is active")

    translatable = models.BooleanField(
        default=True, help_text="If True, category name is a translation key"
    )

    # Marks a row as test/scratch data. Excluded from ``export_catalog`` (and,
    # transitively, from every CategoryFeature link on it) so test data never
    # ships as a committed catalog fixture. Not a runtime-visibility gate
    # (see docs/catalog-fixtures-sync.md §5) — only export filters on it.
    is_test = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Test/scratch data — excluded from export_catalog fixtures.",
    )

    features = models.ManyToManyField(
        Feature,
        related_name="categories",
        through="CategoryFeature",
        through_fields=("category", "feature"),
        blank=True,
    )

    # Frozen claim key `categories/category/<pk>` (both icons in one claim).
    cdn_claim = CdnClaim(
        service="categories", entity_type="category",
        proof="tests/test_cdn_claims.py::test_category_icons_survive_sweep",
    )

    class Meta:
        # Merged Meta — the ported source had a SECOND ``class Meta`` that
        # shadowed the first, so the revision index was silently dropped.
        verbose_name_plural = "categories"
        indexes = [
            models.Index(fields=["revision"], name="cat_category_revision_idx"),
            # The re-import lookup key: load_catalog resolves a fixture row to
            # a live row by (external_source, external_id) before it tries the
            # slug. Not a UNIQUE constraint — a catalog may legitimately hold
            # two rows carrying the same source id (a hand-split node), and the
            # loader reports that ambiguity rather than letting the DB refuse
            # an unrelated write.
            models.Index(
                fields=["external_source", "external_id"],
                name="cat_category_extid_idx",
            ),
        ]

    def __str__(self):
        return translate(self.name)

    @classmethod
    def from_db(cls, db, field_names, values):
        # Remember the slug this row was READ with, so ``save`` can tell a
        # rename from a plain edit without a second query per save. A
        # deferred slug stays ``None`` and ``save`` falls back to one read.
        instance = super().from_db(db, field_names, values)
        instance._loaded_slug = instance.__dict__.get("slug")
        return instance

    def _retiring_slug(self):
        """The slug this save moves AWAY from, or ``None`` when it stays."""
        if self._state.adding or not self.pk:
            return None
        old = getattr(self, "_loaded_slug", None)
        if old is None:
            old = (
                Category.objects.filter(pk=self.pk)
                .values_list("slug", flat=True)
                .first()
            )
        return old if old and old != self.slug else None

    def save(self, *args, **kwargs):
        # The category write, the copy_parent_features side effects and the
        # category.changed event emitted by the post_save receiver commit as
        # ONE transaction — the invalidation event leaves iff the row
        # committed (outbox atomicity; a lost invalidation strands every
        # downstream categories.features cache).
        #
        # A slug RENAME is part of the same transaction: the old slug is
        # kept as a :class:`CategorySlugAlias` so every address that carried
        # it (a shared link, a bookmark, a search `category=` segment) keeps
        # resolving — ``by-slug`` answers it with a redirect. A slug a row
        # takes over (new or renamed) stops being an alias at the same
        # moment, because a live row always outranks a retired spelling.
        retired = self._retiring_slug()
        created = self._state.adding
        with mutate_and_emit():
            super().save(*args, **kwargs)
            if created or retired is not None:
                CategorySlugAlias.objects.filter(slug=self.slug).delete()
            if retired is not None:
                CategorySlugAlias.objects.update_or_create(
                    slug=retired, defaults={"category": self}
                )
        self._loaded_slug = self.slug

    def clean(self):
        if self.pk:
            validate_features(self)

    @property
    def live_children(self) -> list:
        """The children a READER can see — the rows ``GET /children/`` returns.

        NOT ``tn_children_pks``/``tn_children_count``. Those are treenode's
        denormalised structure columns: they count every row that hangs off
        this one, soft-deleted and retired included, and treenode recomputes
        them from the whole table on any structural change, so they cannot be
        corrected in place. On a live stand a services root read
        ``tn_children_pks: "68,67,221"`` while ``/children/`` returned one row
        — 67 and 68 were ``deleted`` — so every client rule built on that
        column (leaf-ness, child counts, the one-child wrapper check) was
        counting ghosts.

        The rule here is the reader's own: :func:`views.visible_categories`,
        the single definition ``children``, ``roots`` and ``by-slug`` answer
        to. So this list IS what ``GET /<id>/children/`` returns, in the same
        order — a count that disagrees with the list under it is the defect
        this replaces.

        Free when a read prefetched it (``views.with_live_children`` fills
        ``_live_children``); ONE query for this row otherwise, memoised.
        """
        cached = getattr(self, "_live_children", None)
        if cached is None:
            from .views import visible_categories

            cached = list(
                visible_categories()
                .filter(tn_parent=self)
                .order_by("-tn_priority", "id")
            )
            self._live_children = cached
        return cached

    @property
    def live_children_count(self) -> int:
        """How many children a reader can see — see :attr:`live_children`."""
        return len(self.live_children)

    @property
    def resolved_children_as(self) -> str | None:
        """How this node's children are presented — see :func:`resolve_children_as`.

        "Has children" is the LIVE count (:attr:`live_children`), not
        treenode's: a node whose every child is soft-deleted is a leaf to
        every reader, and answering `tiles` for it sends a storefront to draw
        a grid of nothing.
        """
        return resolve_children_as(
            self.children_as, self.children_as_derived, bool(self.live_children_count)
        )

    def get_all_features(self):
        """All features for this category, including inherited from ancestors.

        Returns a QuerySet ordered by this category's feature order first,
        then ancestors' (nearest ancestor first) — each feature *slug* appears
        once. Deduplication is by ``slug``, not by feature id: an ``inherit``
        override creates a *new* Feature row that shares the parent's slug, so
        the child category ends up linking its override while the ancestor
        still links the original. The version closest to this category wins
        (self beats ancestors, nearer ancestor beats farther), so the resolved
        schema, ``categories.features`` and the value-validation pipeline all
        see the effective override — making the docstring's "each feature slug
        appears once" true (H-1). Slug-less features (e.g. ``header`` rows) are
        never collapsed: they dedup by row id only.
        """
        ordered_ids = []
        seen_slugs = set()
        seen_ids = set()

        def append_from_category(cat):
            for link in cat.category_features.all().order_by("order", "id").select_related("feature"):
                feature = link.feature
                if feature is None:
                    continue
                slug = (feature.slug or "").strip()
                if slug:
                    if slug in seen_slugs:
                        continue
                    seen_slugs.add(slug)
                elif feature.pk in seen_ids:
                    continue
                seen_ids.add(feature.pk)
                ordered_ids.append(feature.pk)

        append_from_category(self)
        # Ancestors nearest-first: tn_ancestors_pks is root-first, so reverse it.
        ancestors_by_pk = {str(a.pk): a for a in self.get_ancestors_queryset()}
        for anc_pk in reversed(self.get_ancestors_pks()):
            ancestor = ancestors_by_pk.get(str(anc_pk))
            if ancestor is not None:
                append_from_category(ancestor)

        if not ordered_ids:
            return Feature.objects.none()

        ordering = Case(
            *[When(pk=pk, then=pos) for pos, pk in enumerate(ordered_ids)],
            output_field=IntegerField(),
        )
        return Feature.objects.filter(pk__in=ordered_ids).order_by(ordering)

    def get_feature_schema(self) -> dict:
        """Complete feature schema for this category, keyed by feature ID."""
        schema = {}
        for feature in self.get_all_features():
            schema[str(feature.pk)] = {
                "name": feature.name,
                "slug": feature.slug,
                "mandatory": feature.mandatory,
                "showAsBadge": feature.show_as_badge,
                "showAtTitle": feature.show_at_title,
                # Not camelCased — the canon's key IS `visibility`, one word.
                "visibility": feature.visibility,
                # Likewise `axis_role`, and the RESOLVED one: a reader acts on
                # the answer, not on which of the two columns produced it.
                "axis_role": feature.resolved_axis_role,
                "rules": feature.rules or [],
                "description": feature.description,
                "example": feature.example,
                "default": feature.default,
                "hints": feature.hints or [],
                "group": feature.group,
                "config": feature.get_config_with_defaults(),
            }
        return schema

    def feature_defs(self) -> list:
        """Resolved feature definitions for the value-validation pipeline.

        Returns a list of dicts consumable by stapel-attributes'
        ``coerce_feature_defs`` (a superset of ``FeatureDef``'s fields). This
        is what the ``categories.features`` comm Function serializes so
        consumers (stapel-listings) validate values without importing this
        module.

        ``show_at_title`` / ``show_as_badge`` / ``translate`` MUST cross the
        boundary: attributes' ``dto_to_dao`` reads them off the FeatureDef to
        build the title/badge projections — omitting them yields empty
        ``features_title`` / ``features_badges`` downstream. ``rules`` MUST
        cross it for the same reason: requiredness and visibility come from
        ``evaluate_rules``, so a dropped rule set silently reverts the whole
        category to static ``mandatory``. The form metadata crosses so a
        consumer renders help/placeholder/sections without a second call.

        ``visibility`` (the disclosure axis — not the rules' show/hide effects)
        MUST cross it too: stapel-listings stamps it onto every stored value at
        write time, and a definition that arrives without it stamps ``public``,
        which publishes the VIN this axis exists to keep off a public page.

        ``axis_role`` crosses because it is the ONLY thing that says which of
        these features is the make and which is the model. A consumer that
        does not get it goes back to matching slugs against a table of its
        own, which is the state this key ended.
        """
        return [feature_def_dict(feature) for feature in self.get_all_features()]


def feature_def_dict(feature) -> dict:
    """One resolved feature definition — the shape ``feature_defs`` ships.

    Extracted so the effective (intersected) schema of a `chips` parent
    serializes through the SAME builder: a key added here reaches both
    readers or neither.
    """
    return {
        "id": feature.pk,
        "slug": feature.slug,
        "name": feature.name,
        "mandatory": feature.mandatory,
        "show_at_title": feature.show_at_title,
        "show_as_badge": feature.show_as_badge,
        "visibility": feature.visibility,
        # The RESOLVED role (authored, else derived, else None) — a consumer
        # acts on the answer, not on which column produced it.
        "axis_role": feature.resolved_axis_role,
        "translate": feature.translate,
        "rules": feature.rules or [],
        "description": feature.description,
        "example": feature.example,
        "default": feature.default,
        "hints": feature.hints or [],
        "group": feature.group,
        "config": feature.get_config_with_defaults(),
    }


class CategorySlugAlias(models.Model):
    """A slug a category USED to answer to.

    Written by :meth:`Category.save` whenever a row's slug moves — a
    source-side rename applied by ``load_catalog``, an admin edit, a bulk
    command — and read by the ``by-slug`` endpoint and the
    ``categories.by_slug`` comm Function, which resolve a retired spelling to
    the row it now names. The endpoint answers with a 301 to the current
    slug, so a client learns the canonical address rather than living on the
    old one; the Function answers the ancestry outright, because a search
    address is not a page and has nothing to redirect.

    One row per retired slug (``slug`` is unique across the table, as it is
    across ``Category``), pointing at the row that holds the name now. A slug
    that comes back to life — a category renamed back, a new row created
    under it — deletes the alias: a live row always outranks a retired one.
    Deleting the category deletes its aliases; a hard-deleted row has no
    address to redirect to.
    """

    slug = models.CharField(max_length=255, unique=True)
    category = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name="slug_aliases",
    )
    retired_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "category slug alias"
        verbose_name_plural = "category slug aliases"

    def __str__(self):
        return f"{self.slug} -> {self.category.slug}"


def retired_slug_target(slug: str, visible):
    """The category a RETIRED ``slug`` now names, if ``visible`` still shows it.

    ``visible`` is the queryset of rows the caller is allowed to serve (the
    public tree's :func:`stapel_categories.views.visible_categories`, or an
    unfiltered ``Category.objects``); an alias whose target that queryset does
    not contain answers ``None``, exactly as a live slug in that state would.
    """
    alias = CategorySlugAlias.objects.filter(slug=slug).only("category_id").first()
    if alias is None:
        return None
    return visible.filter(pk=alias.category_id).first()


class CategoryFeature(models.Model):
    """Through table storing feature order within a category."""

    category = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name="category_features"
    )
    feature = models.ForeignKey(
        Feature, on_delete=models.CASCADE, related_name="feature_categories"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = (("category", "feature"),)
        ordering = ["order", "id"]


class CategoryLink(models.Model):
    """A pointer drawn among one category's children, leading to another.

    The tree stays one tree. A curated group ("everything you can rent",
    a section that gathers the same node under a second root) is this table,
    not a second node: a second row for the same subject would be a second
    place its name, its features and its listings could disagree.

    ``order`` is the position the pointer takes AMONG the source's children —
    they are drawn mixed in with the real ones, not appended after them, and
    a storefront that renders children renders these without knowing the
    table exists. Everything else about the pointer belongs to the target:
    its slug, its address and its breadcrumbs, so following one lands on the
    target's own page rather than on a copy.

    ``external_source`` says WHO created the link, and it is the whole of the
    reload discipline: ``load_catalog`` deletes and recreates only the links
    whose source it is carrying, so an operator's own links survive a
    catalogue re-import. Same rule ``children_as`` follows — an authored
    value is never overwritten by a derivation.
    """

    source = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name="links",
        help_text="The category whose children this pointer is drawn among.",
    )
    target = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name="linked_from",
        help_text="The category the pointer leads to.",
    )
    order = models.PositiveIntegerField(
        default=0,
        help_text=(
            "Position among the source's children — the pointer is inserted "
            "at this index into the child list, not appended after it."
        ),
    )
    label = models.CharField(
        max_length=200, blank=True, default="",
        help_text=(
            "Text drawn on the pointer — a translation key, like `name`. "
            "Empty means the target's own name."
        ),
    )
    external_source = models.CharField(
        max_length=32, blank=True, default="",
        help_text=(
            "Who created this link: an importer's name, or `storefront` for "
            "an operator's own. A catalogue reload rewrites only the links "
            "carrying the source it loads."
        ),
    )

    class Meta:
        unique_together = (("source", "target"),)
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.source_id} -> {self.target_id}"

    def clean(self):
        if self.source_id and self.source_id == self.target_id:
            raise ValidationError(
                {"target": _("A category cannot link to itself")}
            )


@receiver(post_save, sender=CategoryLink)
@receiver(post_delete, sender=CategoryLink)
def touch_source_on_link_change(sender, instance, **kwargs):
    """A link changes the SOURCE's child list, so the source is rewritten.

    The public tree reads are cached on a fingerprint of the category
    table's revision state, and nothing in that fingerprint moves when a
    link is written. Saving the source bumps its revision and emits
    ``category.changed`` — the same invalidation any other change to its
    children performs — so a pointer appears at the next read rather than
    when a five-minute timeout runs out.
    """
    source = Category.objects.filter(pk=instance.source_id).first()
    if source is not None:
        source.save()


@receiver(post_save, sender=Category)
def copy_parent_features(sender, instance, created, **kwargs):
    """When a new child category is created, copy the parent's features.

    Copies the parent's M2M feature relationships to the newly created
    child, preserving order.
    """
    if created and instance.tn_parent:
        parent_features = instance.tn_parent.category_features.all().order_by("order", "id")
        for parent_link in parent_features:
            CategoryFeature.objects.create(
                category=instance,
                feature=parent_link.feature,
                order=parent_link.order,
            )


@receiver(post_save, sender=Category)
def emit_category_changed_on_save(sender, instance, **kwargs):  # emit-check: ok — post_save receiver, called by Django's signal dispatcher, not by a call site
    """Emit ``category.changed`` so downstream caches (e.g. listings) invalidate."""
    from .events import publish_category_changed

    publish_category_changed(instance.pk, instance.revision)


@receiver(post_save, sender=Feature)
def emit_category_changed_on_feature_save(sender, instance, **kwargs):  # emit-check: ok — post_save receiver, called by Django's signal dispatcher, not by a call site
    """A feature edit changes every category referencing it — emit for each.

    Cost note: this is an N-fanout (N emits + N outbox rows) synchronous in the
    save's transaction, where N = categories directly referencing this feature.
    N is bounded by the M2M (``distinct`` guards against duplicate rows), but
    the inheritance model lets a shared/root feature sit on many categories, so
    N can be large for a widely-used feature. Over-emitting is safe
    (invalidation is idempotent); if the fanout ever hurts, batch it behind a
    single coalescing event rather than dropping invalidations.
    """
    from .events import publish_category_changed

    for cat in Category.objects.filter(features=instance).only("pk", "revision").distinct():
        publish_category_changed(cat.pk, cat.revision)
