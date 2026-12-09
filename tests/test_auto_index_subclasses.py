"""Subclass-aware auto-index and package registration (django-icv-search#67)."""

from __future__ import annotations

import pytest
from django.db.models.signals import post_save
from django.test import override_settings

from icv_search.auto_index import (
    connect_auto_index_signals,
    disconnect_auto_index_signals,
    register_auto_index,
    unregister_auto_index,
)
from icv_search.backends import reset_search_backend
from icv_search.backends.dummy import DummyBackend, _documents

pytestmark = pytest.mark.django_db(transaction=True)

_BASE = {"model": "search_testapp.Article", "async": False, "auto_create": True}


def _indexed(pk) -> bool:
    return any(str(pk) in docs for docs in _documents.values())


def only_published(instance) -> bool:
    return instance.is_published


@pytest.fixture(autouse=True)
def _reset(settings):
    settings.ICV_SEARCH_BACKEND = "icv_search.backends.dummy.DummyBackend"
    settings.ICV_SEARCH_AUTO_SYNC = False
    reset_search_backend()
    DummyBackend.reset()
    yield
    unregister_auto_index("articles")
    disconnect_auto_index_signals(["articles"])
    DummyBackend.reset()
    reset_search_backend()


class TestIncludeSubclasses:
    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": _BASE})
    def test_without_the_option_a_subclass_save_is_not_indexed(self):
        """The gap the option closes: Django sends the subclass as sender."""
        from search_testapp.models import FeatureArticle

        connect_auto_index_signals()
        article = FeatureArticle.objects.create(title="MTI", body="x")
        assert not _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": {**_BASE, "include_subclasses": True}})
    def test_multi_table_subclass_is_indexed(self):
        from search_testapp.models import FeatureArticle

        connect_auto_index_signals()
        article = FeatureArticle.objects.create(title="MTI", body="x")
        assert _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": {**_BASE, "include_subclasses": True}})
    def test_proxy_subclass_is_indexed_and_removed(self):
        from search_testapp.models import ArticleProxy

        connect_auto_index_signals()
        article = ArticleProxy.objects.create(title="Proxy", body="x")
        assert _indexed(article.pk)
        pk = article.pk
        article.delete()
        assert not _indexed(pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": {**_BASE, "include_subclasses": True}})
    def test_base_model_still_indexed(self):
        from search_testapp.models import Article

        connect_auto_index_signals()
        article = Article.objects.create(title="Base", body="x")
        assert _indexed(article.pk)

    @override_settings(
        ICV_SEARCH_AUTO_INDEX={
            "articles": {
                **_BASE,
                "include_subclasses": True,
                "should_update": "tests.test_auto_index_subclasses.only_published",
            }
        }
    )
    def test_predicate_applies_to_subclasses_and_removes_on_false(self):
        from search_testapp.models import FeatureArticle

        connect_auto_index_signals()
        article = FeatureArticle.objects.create(title="Live", body="x")
        assert _indexed(article.pk)
        article.is_published = False
        article.save()
        assert not _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": {**_BASE, "include_subclasses": True}})
    def test_disconnect_removes_every_subclass_receiver(self):
        from search_testapp.models import ArticleProxy, FeatureArticle

        connect_auto_index_signals()
        disconnect_auto_index_signals(["articles"])
        assert not _indexed(FeatureArticle.objects.create(title="a").pk)
        assert not _indexed(ArticleProxy.objects.create(title="b").pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": {**_BASE, "include_subclasses": True}})
    def test_subclass_prepared_after_startup_is_connected(self):
        from search_testapp.models import Article

        connect_auto_index_signals()

        class LateArticleProxy(Article):
            class Meta:
                app_label = "search_testapp"
                proxy = True

        assert post_save.has_listeners(LateArticleProxy)
        article = LateArticleProxy.objects.create(title="Late", body="x")
        assert _indexed(article.pk)


class TestRegisterAutoIndex:
    @override_settings(ICV_SEARCH_AUTO_INDEX={})
    def test_registration_indexes_without_settings(self):
        from search_testapp.models import Article

        connect_auto_index_signals()
        register_auto_index("articles", Article, **{k: v for k, v in _BASE.items() if k != "model"})
        article = Article.objects.create(title="Registered", body="x")
        assert _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={})
    def test_registration_before_connect_connects_with_the_rest(self):
        from search_testapp.models import Article

        register_auto_index("articles", "search_testapp.Article", **{"async": False, "auto_create": True})
        connect_auto_index_signals()
        article = Article.objects.create(title="Early", body="x")
        assert _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={"articles": None})
    def test_settings_none_disables_a_registration(self):
        from search_testapp.models import Article

        connect_auto_index_signals()
        register_auto_index("articles", Article, auto_create=True)
        article = Article.objects.create(title="Disabled", body="x")
        assert not _indexed(article.pk)

    @override_settings(
        ICV_SEARCH_AUTO_INDEX={
            "articles": {**_BASE, "should_update": "tests.test_auto_index_subclasses.only_published"}
        }
    )
    def test_settings_entry_replaces_a_registration(self):
        from search_testapp.models import Article

        connect_auto_index_signals()
        register_auto_index("articles", Article, auto_create=True)
        article = Article.objects.create(title="Hidden", body="x", is_published=False)
        assert not _indexed(article.pk)

    @override_settings(ICV_SEARCH_AUTO_INDEX={})
    def test_unregister_disconnects(self):
        from search_testapp.models import Article

        connect_auto_index_signals()
        register_auto_index("articles", Article, auto_create=True)
        unregister_auto_index("articles")
        article = Article.objects.create(title="Gone", body="x")
        assert not _indexed(article.pk)
