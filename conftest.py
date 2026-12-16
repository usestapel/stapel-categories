def pytest_configure(config):
    from django.conf import settings

    from stapel_core.testing import BASE_REST_FRAMEWORK

    if not settings.configured:
        settings.configure(
            SECRET_KEY="test-secret-key-not-for-production",
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django.contrib.sessions",
                "django.contrib.staticfiles",
                "django.contrib.admin",
                "django.contrib.messages",
                # Every stapel host gets this from COMMON_INSTALLED_APPS; this
                # instance did not, and core's error catalogues live in THIS
                # app's package directory (stapel_core/django/translations).
                # Without it the instance cannot resolve the forty-two
                # core-owned codes a real deployment resolves fine, so
                # tests/test_error_i18n.py would have been measuring the
                # harness instead of the wheels.
                "stapel_core.django.apps.CommonDjangoConfig",
                "stapel_core.django.users",
                "rest_framework",
                # treenode (django-treenode) registers the tree-cache signals
                # its AppConfig.ready() wires up — required for tn_* fields.
                "treenode",
                # stapel_attributes is an L1 library (no Django app); imported,
                # not installed. Categories depends on its type registry.
                "stapel_categories",
                # The icon-claim proofs run the real CDN sweep (stapel_cdn.testing).
                "stapel_cdn",
            ],
            STAPEL_CDN={"ASSET_TYPES": ("icon",), "REQUIRE_DECODER": False},
            MEDIA_ROOT=__import__("tempfile").mkdtemp(prefix="stapel_categories_media_"),
            AUTH_USER_MODEL="users.User",
            # Header-gated and inert without a matching key, so it changes
            # nothing for any other test. Wired because the catalogue's
            # public list now DEPENDS on the service-principal signal: a
            # fleet service syncing the tree is one of the two readers
            # entitled to retired rows, and a harness that cannot express
            # one cannot test the split (test_public_read.py, Д88).
            MIDDLEWARE=[
                "stapel_core.django.jwt.middleware.ServiceAPIKeyMiddleware",
            ],
            SERVICE_API_KEY="test-service-key",
            STATIC_URL="/static/",
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": ":memory:",
                }
            },
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
            USE_TZ=True,
            ROOT_URLCONF="stapel_categories.tests.urls",
            CACHES={
                "default": {
                    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                },
            },
            # Synchronous in-process comm with schema validation ON, so the
            # committed contracts in schemas/ are enforced by the tests.
            STAPEL_BUS_BACKEND="stapel_core.bus.backends.memory.MemoryBus",
            STAPEL_COMM={
                "OUTBOX_ENABLED": False,
                "ACTION_TRANSPORT": "inprocess",
                "VALIDATE_SCHEMAS": True,
            },
            MIGRATION_MODULES={
                "users": None,
                "cdn": None,
            },
            # A harness that writes its own settings must still carry core's
            # exception handler, or DRF's default takes over and every refusal
            # no view code raises — 401/403 from authenticators and permission
            # classes, 404 from get_object_or_404, 405/406/415 from dispatch,
            # 429 from a throttle — answers a bare {"detail": ...} instead of
            # the fleet envelope (stapel_core.error_envelope.W001). Only this
            # one key: the rest of DRF's defaults stay as the suite had them.
            # Read off core's own test preset, never re-typed here.
            REST_FRAMEWORK={
                "EXCEPTION_HANDLER": BASE_REST_FRAMEWORK["EXCEPTION_HANDLER"],
            },
        )
        import django
        django.setup()

        from stapel_core.comm.schemas import autoload_schemas
        autoload_schemas()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _clear_treenode_state():
    """django-treenode keeps two process-global stores that survive the
    per-test transaction rollback: a tree cache (Django cache backend) and a
    WeakSet of live model instances it back-fills tn_* fields into
    (``treenode.memory.__refs__``). Under sqlite ``:memory:`` PKs are reused
    across rolled-back tests, so a stale ref/cache entry from an earlier test
    would shadow a new instance with the same PK — clear both around every
    test so tree lookups are always recomputed from the current DB."""
    from django.core.cache import cache
    from treenode.memory import clear_refs

    from stapel_categories.models import Category, Feature

    def _reset():
        cache.clear()
        clear_refs(Category)
        clear_refs(Feature)

    _reset()
    yield
    _reset()


@pytest.fixture
def api_client():
    from rest_framework.test import APIClient
    return APIClient()
