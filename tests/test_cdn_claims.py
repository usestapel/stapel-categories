"""Category and feature icons are claimed, so the CDN's unclaimed-upload sweep
never reaps them.

Every test writes through the module's own paths (model save, the fixture
loader, ``claims.update``) and then runs the real CDN sweep a TTL plus an hour
ahead (``stapel_cdn.testing.sweep_survival``). Before 0.26.0 nothing registered
``Feature.icon`` / ``Category.catalog_icon`` / ``Category.carousel_icon``, so
every icon uploaded through the CDN was destroyed 48 h later.
"""
import tempfile

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import transaction

from stapel_categories import catalog_fixtures as cf
from stapel_categories import catalog_load as cl
from stapel_categories.models import Category, Feature

pytestmark = pytest.mark.django_db


@pytest.fixture
def operator(db):
    return get_user_model().objects.create_user(username="op", email="op@example.com", password="x")


def _holders(ref):
    from stapel_cdn.models import Image

    return Image.objects.get(file_hash=ref.split("/")[1]).refs


def test_the_claim_keys_are_frozen():
    """A host that patched the defect holds claims under these keys."""
    from stapel_core.django.cdn.claims import claim_key, claim_refs

    ref_a, ref_b, ref_c = (f"icon/{c * 64}" for c in "abc")
    cat = Category(pk=7, name="x", catalog_icon=ref_a, carousel_icon=ref_b)
    assert claim_key(cat) == ("categories", "category", "7")
    assert claim_refs(cat) == {ref_a, ref_b}
    feat = Feature(pk=9, name="y", icon=ref_c)
    assert claim_key(feat) == ("categories", "feature", "9")
    assert claim_refs(feat) == {ref_c}


def test_named_assets_and_urls_are_not_claimed():
    from stapel_core.django.cdn.claims import claim_refs

    cat = Category(pk=1, name="x", catalog_icon="catalog/asset-name", carousel_icon="https://cdn.example/a.png")
    assert claim_refs(cat) == frozenset()
    assert claim_refs(Feature(pk=2, name="y", icon="feature-icons/color")) == frozenset()


def test_category_icons_survive_sweep(operator):
    from stapel_cdn.testing import sweep_survival

    with sweep_survival() as media:
        catalog, carousel = media.upload_image(operator), media.upload_image(operator)
        cat = Category.objects.create(name="Phones", slug="phones", catalog_icon=catalog, carousel_icon=carousel)
        media.assert_survives(catalog)
        media.assert_survives(carousel)
        assert _holders(catalog) == [f"categories/category/{cat.pk}"]

        # a soft-deleted category keeps its icons: an operator can restore it
        cat.deleted = True
        cat.save()
        media.assert_survives(catalog)
        cat.deleted = False
        cat.save()

        # replacing one icon releases it and claims the new one
        new = media.upload_image(operator)
        cat.catalog_icon = new
        cat.save()
        media.assert_reaped(catalog)
        media.assert_survives(new)
        media.assert_survives(carousel)

        # a hard delete releases both
        cat.delete()
        media.assert_reaped(new)
        assert media.resolve(carousel) is None


def test_feature_icon_survives_sweep(operator):
    from stapel_cdn.testing import sweep_survival

    with sweep_survival() as media:
        icon = media.upload_image(operator)
        feat = Feature.objects.create(name="Color", slug="color", config={"type": "int", "min": 0}, icon=icon)
        media.assert_survives(icon)
        assert _holders(icon) == [f"categories/feature/{feat.pk}"]

        feat.delete()
        media.assert_reaped(icon)


def test_icons_written_by_the_fixture_loader_survive_sweep(operator):
    from stapel_cdn.testing import sweep_survival

    with sweep_survival() as media:
        cat_icon, feat_icon = media.upload_image(operator), media.upload_image(operator)
        with tempfile.TemporaryDirectory() as out:
            call_command("export_catalog", out=out)
            cf_path = f"{out}/{cf.CATEGORIES_FILE}"
            ft_path = f"{out}/{cf.FEATURES_FILE}"
            with open(cf_path, "w", encoding="utf-8") as fh:
                fh.write(cf.canonical_json([{
                    "slug": "toys", "parent_slug": None, "name": "Toys", "comment": "",
                    "catalog_icon": cat_icon, "carousel_icon": "", "carousel_enabled": False,
                    "active": True, "translatable": True, "features": [],
                }]))
            with open(ft_path, "w", encoding="utf-8") as fh:
                fh.write(cf.canonical_json([{
                    "slug": "weight", "name": "Weight", "icon": feat_icon,
                    "config": {"type": "int", "min": 0},
                }]))
            report = cl.load_catalog(out)
        assert not report.failed, report
        assert Category.objects.get(slug="toys").catalog_icon == cat_icon
        media.assert_survives(cat_icon)
        media.assert_survives(feat_icon)


def test_claims_update_publishes_a_queryset_write(operator):
    from stapel_cdn.testing import sweep_survival
    from stapel_core.django.cdn import claims
    from stapel_core.django.cdn.claims import UntrackedCdnRefWrite

    with sweep_survival() as media:
        cat = Category.objects.create(name="Phones", slug="phones")
        icon = media.upload_image(operator)
        # the bare queryset write is refused: it would claim nothing
        with pytest.raises(UntrackedCdnRefWrite), transaction.atomic():
            Category.objects.filter(pk=cat.pk).update(catalog_icon=icon)
        claims.update(Category.objects.filter(pk=cat.pk), catalog_icon=icon)
        media.assert_survives(icon)


def test_a_write_to_other_columns_needs_no_claim_call():
    """The module's own queryset writes (draft, deleted, derived columns) never
    touch an icon, so they stay plain ``update()``."""
    cat = Category.objects.create(name="Phones", slug="phones")
    assert Category.objects.filter(pk=cat.pk).update(draft="x", deleted=True) == 1


def test_the_migration_changes_no_column():
    """0012 only re-types the three columns as ref fields; the DB type is the same."""
    from importlib import import_module

    ops = import_module("stapel_categories.migrations.0012_cdn_ref_fields").Migration.operations
    assert sorted((type(o).__name__, o.model_name, o.name) for o in ops) == [
        ("AlterField", "category", "carousel_icon"),
        ("AlterField", "category", "catalog_icon"),
        ("AlterField", "feature", "icon"),
    ]
