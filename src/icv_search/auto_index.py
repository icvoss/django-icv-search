"""Automatic indexing of Django models via ICV_SEARCH_AUTO_INDEX configuration."""

from __future__ import annotations

import logging
import threading
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from django.apps import apps
from django.db import transaction
from django.db.models.signals import class_prepared, post_delete, post_save
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)

# Thread-local storage for skip_index_update context manager
_skip_state = threading.local()

# Registry of currently-connected signal handlers.
# Maps dispatch_uid → model class so we can pass the correct sender on disconnect.
# Format: {"icv_search_auto_index_save_articles": <class Article>, ...}
_connected_signals: dict[str, type] = {}


# Sentinel used to distinguish "field absent" from "field present but None".
_SENTINEL = object()


def _is_skipped() -> bool:
    """Check if auto-indexing is currently skipped (via context manager)."""
    return getattr(_skip_state, "skip", False)


def _is_soft_deleted(instance: Any) -> bool:
    """Return ``True`` if the instance has been soft-deleted.

    Checks two common soft-delete field conventions:

    - ``is_deleted`` (boolean) — returns ``True`` when the field value is
      truthy.
    - ``deleted_at`` (nullable datetime) — returns ``True`` when the field
      value is not ``None``.

    Returns ``False`` for instances that have neither field (i.e. models that
    do not use soft deletion).
    """
    is_deleted = getattr(instance, "is_deleted", None)
    if is_deleted is not None and is_deleted:
        return True

    deleted_at = getattr(instance, "deleted_at", _SENTINEL)
    return deleted_at is not _SENTINEL and deleted_at is not None


@contextmanager
def skip_index_update() -> Generator[None, None, None]:
    """Context manager to temporarily disable auto-indexing.

    Useful for bulk imports, data migrations, and test factories where
    you don't want every individual save to trigger an index update.

    The context manager is nestable — the outer skip remains active until
    the outermost ``with`` block exits.

    Example::

        from icv_search.auto_index import skip_index_update

        with skip_index_update():
            Article.objects.bulk_create(articles)
            # No search index updates during this block

        # Auto-indexing resumes here
    """
    old = getattr(_skip_state, "skip", False)
    _skip_state.skip = True
    try:
        yield
    finally:
        _skip_state.skip = old


def _get_auto_index_config() -> dict[str, dict[str, Any]]:
    """Read ICV_SEARCH_AUTO_INDEX from Django settings."""
    from django.conf import settings

    return getattr(settings, "ICV_SEARCH_AUTO_INDEX", {})


def _handle_post_save(
    sender: type,
    instance: Any,
    created: bool,
    index_name: str,
    config: dict[str, Any],
    **kwargs: Any,
) -> None:
    """Handle post_save signal for an auto-indexed model."""
    if _is_skipped():
        return

    if not config.get("on_save", True):
        return

    # Check should_update callable
    should_update_path = config.get("should_update")
    if should_update_path:
        func = import_string(should_update_path)
        if not func(instance):
            logger.debug(
                "Skipping auto-index for %s (pk=%s) — should_update returned False.",
                sender.__name__,
                instance.pk,
            )
            # A predicate can change after a document has already been indexed
            # (for example, when an article is unpublished). Remove that stale
            # document after commit rather than leaving it searchable.
            _schedule_removal_after_commit(instance, index_name, config, using=kwargs.get("using"))
            return

    # Soft-delete awareness: if the instance has been soft-deleted, remove it
    # from the index rather than indexing it.  This handles the common pattern
    # where soft_delete() sets is_deleted=True (or deleted_at) and calls
    # save(), which fires post_save.
    if _is_soft_deleted(instance):
        logger.debug(
            "Auto-removing soft-deleted %s (pk=%s) from index '%s'.",
            sender.__name__,
            instance.pk,
            index_name,
        )
        _schedule_removal_after_commit(instance, index_name, config, using=kwargs.get("using"))
        return

    transaction.on_commit(lambda: _index_instance(instance, index_name, config), using=kwargs.get("using"))


def _handle_post_delete(
    sender: type,
    instance: Any,
    index_name: str,
    config: dict[str, Any],
    **kwargs: Any,
) -> None:
    """Handle post_delete signal for an auto-indexed model."""
    if _is_skipped():
        return

    if not config.get("on_delete", True):
        return

    _schedule_removal_after_commit(instance, index_name, config, using=kwargs.get("using"))


def _schedule_removal_after_commit(
    instance: Any,
    index_name: str,
    config: dict[str, Any],
    *,
    using: str | None,
) -> None:
    """Remove an existing indexed document after the current transaction commits."""
    if instance.pk is None:
        return

    document_id = str(instance.pk)

    from icv_search.models import SearchIndex

    def remove_after_commit() -> None:
        # Do not create an otherwise unused index merely because a new object
        # is ineligible for indexing or is deleted before its first save.
        # Check at commit time so a preceding eligible save in this transaction
        # can create its index before this removal runs.
        if not SearchIndex.objects.filter(name=index_name).exists():
            return
        _remove_document(document_id, index_name, config)

    transaction.on_commit(remove_after_commit, using=using)


def _get_debounce_seconds() -> int:
    """Read ICV_SEARCH_DEBOUNCE_SECONDS from Django settings."""
    from django.conf import settings

    return getattr(settings, "ICV_SEARCH_DEBOUNCE_SECONDS", 0)


def _get_debounce_max_buffer_size() -> int:
    """Read ICV_SEARCH_DEBOUNCE_MAX_BUFFER_SIZE from Django settings."""
    from django.conf import settings

    return getattr(settings, "ICV_SEARCH_DEBOUNCE_MAX_BUFFER_SIZE", 500)


def _debounce_buffer_append(
    *,
    index_pk: str,
    cache_key: str,
    task_key: str,
    item: Any,
    debounce_seconds: int,
    flush_task_import: str,
    synchronous_fallback: Any,
) -> None:
    """Append *item* to a per-index cache buffer and schedule its flush task.

    Shared by the save-side (document) and delete-side (document ID) debounce
    paths. The flush is scheduled after ``debounce_seconds`` on the first
    item added to an empty buffer, or immediately (``countdown=0``) once the
    buffer reaches ``ICV_SEARCH_DEBOUNCE_MAX_BUFFER_SIZE`` (#7). Without a
    size-triggered early flush, a high-rate save/delete loop accumulates the
    entire buffer in memory and only sends it, as a single unbounded request,
    once the time window finally elapses.

    If scheduling the flush task fails (for example, no Celery broker is
    configured), the buffered item is removed from the buffer and processed
    via ``synchronous_fallback`` immediately, matching the pre-existing
    behaviour: buffered items must never sit unflushed indefinitely because
    no flush could ever be scheduled for them.
    """
    from django.core.cache import caches

    from icv_search.conf import ICV_CACHES_ALIAS

    cache = caches[ICV_CACHES_ALIAS]

    buffer = cache.get(cache_key, [])
    buffer.append(item)
    # Set with a TTL longer than the debounce window to avoid premature expiry.
    cache.set(cache_key, buffer, timeout=debounce_seconds * 3)

    max_buffer_size = _get_debounce_max_buffer_size()
    flush_immediately = max_buffer_size > 0 and len(buffer) >= max_buffer_size

    # Schedule the flush task if not already scheduled. The task_key guard
    # prevents scheduling a second flush for the same buffer while one is
    # already pending, whether that pending flush is time-triggered or was
    # itself size-triggered.
    already_scheduled = cache.get(task_key)
    if already_scheduled and not flush_immediately:
        return

    try:
        flush_task = import_string(flush_task_import)
        countdown = 0 if flush_immediately else debounce_seconds
        flush_task.apply_async(args=[index_pk], countdown=countdown)
        # Mark that a task is scheduled. TTL matches the countdown so a new
        # flush can be scheduled once this one is due to have run.
        cache.set(task_key, True, timeout=max(countdown, 1))
    except Exception:
        logger.warning(
            "Could not schedule debounce flush for buffer '%s'; falling back to synchronous processing for this item.",
            cache_key,
        )
        cache.delete(cache_key)
        try:
            synchronous_fallback()
        except Exception:
            logger.exception("Synchronous fallback failed for buffer '%s'.", cache_key)


def _debounce_document(index_name: str, document: dict[str, Any], debounce_seconds: int) -> None:
    """Buffer a document for debounced indexing.

    Appends the document to a per-index cache buffer and schedules (or
    re-schedules) a Celery task to flush the buffer after the debounce
    window expires (or immediately, once the buffer is large enough; see
    ``_debounce_buffer_append``).
    """
    from icv_search.models import SearchIndex

    try:
        index = SearchIndex.objects.get(name=index_name)
    except SearchIndex.DoesNotExist:
        logger.warning(
            "SearchIndex '%s' not found for debouncing; indexing synchronously.",
            index_name,
        )
        from icv_search.services.documents import index_documents

        try:
            index_documents(index_name, [document])
        except Exception:
            logger.exception("Failed to index document for '%s'.", index_name)
        return

    def _synchronous_fallback() -> None:
        from icv_search.services.documents import index_documents

        index_documents(index, [document])

    _debounce_buffer_append(
        index_pk=str(index.pk),
        cache_key=f"icv_search:debounce:{index.pk}",
        task_key=f"icv_search:debounce_task:{index.pk}",
        item=document,
        debounce_seconds=debounce_seconds,
        flush_task_import="icv_search.tasks.flush_debounce_buffer",
        synchronous_fallback=_synchronous_fallback,
    )


def _debounce_removal(index_name: str, document_id: str, debounce_seconds: int) -> None:
    """Buffer a document ID for debounced removal.

    Mirrors :func:`_debounce_document`, giving the delete path the same
    batching the save path has (#6). Without this, a bulk delete that fires
    per-row ``post_delete`` signals dispatches one Celery task per row.
    """
    from icv_search.models import SearchIndex

    try:
        index = SearchIndex.objects.get(name=index_name)
    except SearchIndex.DoesNotExist:
        logger.warning(
            "SearchIndex '%s' not found for debouncing; removing synchronously.",
            index_name,
        )
        from icv_search.services.documents import remove_documents

        try:
            remove_documents(index_name, [document_id])
        except Exception:
            logger.exception("Failed to remove document for '%s'.", index_name)
        return

    def _synchronous_fallback() -> None:
        from icv_search.services.documents import remove_documents

        remove_documents(index, [document_id])

    _debounce_buffer_append(
        index_pk=str(index.pk),
        cache_key=f"icv_search:debounce_removal:{index.pk}",
        task_key=f"icv_search:debounce_removal_task:{index.pk}",
        item=document_id,
        debounce_seconds=debounce_seconds,
        flush_task_import="icv_search.tasks.flush_debounce_removal_buffer",
        synchronous_fallback=_synchronous_fallback,
    )


def _index_instance(instance: Any, index_name: str, config: dict[str, Any]) -> None:
    """Index a single model instance."""
    if instance.pk is None:
        return

    from icv_search.models import SearchIndex

    if not hasattr(instance, "to_search_document"):
        logger.warning(
            "Model %s does not implement to_search_document() — skipping auto-index.",
            type(instance).__name__,
        )
        return

    # Auto-create the SearchIndex record if configured
    if config.get("auto_create", True):
        _ensure_index_exists(instance, index_name, config)
    else:
        # auto_create=False: skip indexing if no SearchIndex record exists
        if not SearchIndex.objects.filter(name=index_name).exists():
            logger.debug(
                "SearchIndex '%s' does not exist and auto_create=False — skipping.",
                index_name,
            )
            return

    document = instance.to_search_document()

    # Debounce: buffer documents and dispatch a single batch after the window
    debounce_seconds = _get_debounce_seconds()
    if debounce_seconds > 0:
        _debounce_document(index_name, document, debounce_seconds)
        return

    use_async = config.get("async")
    if use_async is None:
        from django.conf import settings as django_settings

        use_async = getattr(django_settings, "ICV_SEARCH_ASYNC_INDEXING", True)

    if use_async:
        try:
            from icv_search.tasks import add_documents

            # Resolve the SearchIndex pk for the task
            try:
                index = SearchIndex.objects.get(name=index_name)
                add_documents.delay(str(index.pk), [document])
                return
            except SearchIndex.DoesNotExist:
                logger.warning(
                    "SearchIndex '%s' not found for async indexing — falling back to sync.",
                    index_name,
                )
        except ImportError:
            logger.debug("Celery not available — falling back to synchronous indexing.")

    # Synchronous fallback
    from icv_search.services.documents import index_documents

    try:
        index_documents(index_name, [document])
    except Exception:
        logger.exception(
            "Failed to auto-index %s (pk=%s) in '%s'.",
            type(instance).__name__,
            instance.pk,
            index_name,
        )


def _remove_document(document_id: str, index_name: str, config: dict[str, Any]) -> None:
    """Remove a single document from the search index after commit."""

    # Debounce: buffer document IDs and dispatch a single batched removal
    # after the window (#6). Mirrors _index_instance's debounce check below,
    # so a bulk delete that fires per-row post_delete signals coalesces into
    # one removal task per index instead of one task per row.
    debounce_seconds = _get_debounce_seconds()
    if debounce_seconds > 0:
        _debounce_removal(index_name, document_id, debounce_seconds)
        return

    use_async = config.get("async")
    if use_async is None:
        from django.conf import settings as django_settings

        use_async = getattr(django_settings, "ICV_SEARCH_ASYNC_INDEXING", True)

    if use_async:
        try:
            from icv_search.models import SearchIndex
            from icv_search.tasks import remove_documents

            try:
                index = SearchIndex.objects.get(name=index_name)
                remove_documents.delay(str(index.pk), [document_id])
                return
            except SearchIndex.DoesNotExist:
                logger.warning(
                    "SearchIndex '%s' not found for async removal — falling back to sync.",
                    index_name,
                )
        except ImportError:
            logger.debug("Celery not available — falling back to synchronous removal.")

    # Synchronous fallback
    from icv_search.services.documents import remove_documents

    try:
        remove_documents(index_name, [document_id])
    except Exception:
        logger.exception(
            "Failed to auto-remove document %s from '%s'.",
            document_id,
            index_name,
        )


def _ensure_index_exists(instance: Any, index_name: str, config: dict[str, Any]) -> None:
    """Create the SearchIndex record and engine index if they do not already exist."""
    from icv_search.models import SearchIndex

    if SearchIndex.objects.filter(name=index_name).exists():
        return

    logger.info(
        "Auto-creating SearchIndex '%s' for %s.",
        index_name,
        type(instance).__name__,
    )

    from icv_search.services.indexing import create_index

    try:
        model_class = type(instance)
        create_index(name=index_name, model_class=model_class)
    except Exception:
        logger.exception("Failed to auto-create SearchIndex '%s'.", index_name)


def _disconnect_signal(signal, dispatch_uid: str) -> bool:
    """Disconnect a signal receiver by dispatch_uid, looking up the sender from the registry.

    Django requires the ``sender`` to be passed when the signal was connected with a
    specific sender.  We keep a registry of connected ``dispatch_uid → model_class``
    mappings so we can supply the correct sender here.

    Args:
        signal: The Django signal instance (post_save or post_delete).
        dispatch_uid: The dispatch UID used when connecting the receiver.

    Returns:
        True if the receiver was disconnected, False if it was not found.
    """
    sender = _connected_signals.get(dispatch_uid)
    disconnected = signal.disconnect(sender=sender, dispatch_uid=dispatch_uid)
    if disconnected:
        _connected_signals.pop(dispatch_uid, None)
    return disconnected


def _disconnect_index(index_name: str) -> None:
    """Disconnect every save and delete receiver connected for one index.

    An index with ``include_subclasses`` has one receiver per sender, each
    under ``<base uid>.<app_label.model>``; the base uid itself covers the
    configured model.
    """
    for kind, signal in (("save", post_save), ("delete", post_delete)):
        base = f"icv_search_auto_index_{kind}_{index_name}"
        for uid in [u for u in _connected_signals if u == base or u.startswith(base + ".")]:
            _disconnect_signal(signal, uid)
        # A receiver tracked by no registry entry (connected before a reload)
        signal.disconnect(dispatch_uid=base)


def disconnect_auto_index_signals(index_names: list[str] | None = None) -> None:
    """Disconnect auto-index signals for the given index names (or all registered).

    Useful in tests when ``override_settings`` changes the config and you need to
    clear any previously-connected handlers before connecting fresh ones.

    Args:
        index_names: Specific index names to disconnect.  When ``None``, disconnects
            all entries currently tracked in the internal registry.
    """
    if index_names is None:
        # Disconnect everything in the registry
        uids = list(_connected_signals.keys())
        for uid in uids:
            signal = post_save if uid.startswith("icv_search_auto_index_save_") else post_delete
            _disconnect_signal(signal, uid)
        _subclass_watch.clear()
        return

    for index_name in index_names:
        _disconnect_index(index_name)
        _subclass_watch.pop(index_name, None)


# ---------------------------------------------------------------------------
# Package registration (icvoss/django-icv-search#67)
# ---------------------------------------------------------------------------

#: Index entries contributed by packages through ``register_auto_index``,
#: keyed by index name. A consumer's ``ICV_SEARCH_AUTO_INDEX`` entry of the
#: same name replaces one; a value of ``None`` there disables it.
_registered_indexes: dict[str, dict[str, Any]] = {}

#: Set once ``connect_auto_index_signals`` has run (normally from
#: ``IcvSearchConfig.ready()``), so a later registration connects at once.
_signals_connected = False

#: Indexes with ``include_subclasses`` whose base model is watched for
#: subclasses prepared after startup: index name -> (base model, config).
_subclass_watch: dict[str, tuple[type, dict[str, Any]]] = {}


def register_auto_index(name: str, model: str | type, **config: Any) -> None:
    """Register an auto-indexed model from a package, without consumer settings.

    Call from the registering package's ``AppConfig.ready()``. The entry takes
    the same keys as an ``ICV_SEARCH_AUTO_INDEX`` value (``on_save``,
    ``on_delete``, ``should_update``, ``include_subclasses``, ``async``,
    ``auto_create``); ``model`` may be an ``"app_label.ModelName"`` label or
    the model class.

    The consumer keeps the last word: an ``ICV_SEARCH_AUTO_INDEX`` entry with
    the same name replaces the registration entirely, and an entry whose
    value is ``None`` disables it.

    Registering again under the same name replaces the earlier registration.
    When icv-search's signals are already connected, the entry connects at
    once; otherwise it connects with the rest in ``IcvSearchConfig.ready()``.
    """
    label = model if isinstance(model, str) else model._meta.label
    _registered_indexes[name] = {**config, "model": label}
    if _signals_connected:
        effective = _effective_auto_index_config()
        _disconnect_index(name)
        _subclass_watch.pop(name, None)
        if effective.get(name) is not None:
            _connect_index(name, effective[name])


def unregister_auto_index(name: str) -> None:
    """Remove a package registration and disconnect its receivers (tests, reloads)."""
    _registered_indexes.pop(name, None)
    _subclass_watch.pop(name, None)
    _disconnect_index(name)


def _effective_auto_index_config() -> dict[str, dict[str, Any]]:
    """Package registrations overlaid by the consumer's settings.

    A settings entry replaces a registration of the same name; a settings
    value of ``None`` removes it.
    """
    merged: dict[str, Any] = dict(_registered_indexes)
    merged.update(_get_auto_index_config())
    return {name: cfg for name, cfg in merged.items() if cfg is not None}


def _sender_uid(base_uid: str, sender: type, base_model: type) -> str:
    """Dispatch uid for one sender: the base uid for the configured model itself."""
    if sender is base_model:
        return base_uid
    return f"{base_uid}.{sender._meta.label_lower}"


def _is_indexable_subclass(candidate: Any, base_model: type) -> bool:
    """True for a concrete or proxy model class strictly below ``base_model``."""
    return (
        isinstance(candidate, type)
        and candidate is not base_model
        and issubclass(candidate, base_model)
        and not candidate._meta.abstract
    )


def _senders_for(model_class: type, index_config: dict[str, Any]) -> list[type]:
    """The configured model, plus every concrete and proxy subclass when asked.

    Django sends ``post_save``/``post_delete`` with the instance's own class
    as sender, so a receiver bound to a base model never sees a multi-table
    or proxy subclass's saves. ``include_subclasses`` binds one receiver per
    subclass so the whole family is indexed under one index.
    """
    senders = [model_class]
    if index_config.get("include_subclasses", False):
        senders += [m for m in apps.get_models() if _is_indexable_subclass(m, model_class)]
    return senders


def _connect_sender(index_name: str, index_config: dict[str, Any], sender: type, base_model: type) -> None:
    """Connect (or, when disabled, disconnect) the save and delete receivers for one sender."""
    save_uid = _sender_uid(f"icv_search_auto_index_save_{index_name}", sender, base_model)
    delete_uid = _sender_uid(f"icv_search_auto_index_delete_{index_name}", sender, base_model)

    # Connect post_save with bound config via closure.
    # When on_save is False, disconnect any stale handler from a prior config.
    if index_config.get("on_save", True):

        def make_save_handler(idx_name: str, cfg: dict[str, Any]):
            def handler(sender: type, instance: Any, created: bool, **kwargs: Any) -> None:
                _handle_post_save(sender, instance, created, index_name=idx_name, config=cfg, **kwargs)

            return handler

        post_save.connect(
            make_save_handler(index_name, index_config),
            sender=sender,
            weak=False,
            dispatch_uid=save_uid,
        )
        _connected_signals[save_uid] = sender
    else:
        # Explicitly remove any previously-registered save handler (with correct sender)
        _disconnect_signal(post_save, save_uid)

    # Connect post_delete with bound config via closure.
    # When on_delete is False, disconnect any stale handler.
    if index_config.get("on_delete", True):

        def make_delete_handler(idx_name: str, cfg: dict[str, Any]):
            def handler(sender: type, instance: Any, **kwargs: Any) -> None:
                _handle_post_delete(sender, instance, index_name=idx_name, config=cfg, **kwargs)

            return handler

        post_delete.connect(
            make_delete_handler(index_name, index_config),
            sender=sender,
            weak=False,
            dispatch_uid=delete_uid,
        )
        _connected_signals[delete_uid] = sender
    else:
        # Explicitly remove any previously-registered delete handler
        _disconnect_signal(post_delete, delete_uid)


def _connect_index(index_name: str, index_config: dict[str, Any]) -> None:
    """Resolve, validate and connect one index entry."""
    model_path = index_config.get("model")
    if not model_path:
        logger.warning(
            "ICV_SEARCH_AUTO_INDEX['%s'] missing 'model' key — skipping.",
            index_name,
        )
        return

    try:
        # Resolve dotted path to model class — expects "app_label.ModelName"
        app_label, model_name = model_path.rsplit(".", 1)
        model_class = apps.get_model(app_label, model_name)
    except (LookupError, ValueError):
        logger.warning(
            "ICV_SEARCH_AUTO_INDEX['%s']: could not resolve model '%s' — skipping.",
            index_name,
            model_path,
        )
        return

    # Validate the model uses SearchableMixin
    if not hasattr(model_class, "to_search_document"):
        logger.warning(
            "ICV_SEARCH_AUTO_INDEX['%s']: model %s does not use SearchableMixin — skipping.",
            index_name,
            model_path,
        )
        return

    senders = _senders_for(model_class, index_config)
    for sender in senders:
        _connect_sender(index_name, index_config, sender, model_class)

    if index_config.get("include_subclasses", False):
        _subclass_watch[index_name] = (model_class, index_config)
        class_prepared.connect(
            _connect_prepared_subclass,
            weak=False,
            dispatch_uid="icv_search_auto_index_class_prepared",
        )
    else:
        _subclass_watch.pop(index_name, None)

    logger.info(
        "Auto-index connected for '%s' → %s (save=%s, delete=%s, senders=%d).",
        index_name,
        model_path,
        index_config.get("on_save", True),
        index_config.get("on_delete", True),
        len(senders),
    )


def _connect_prepared_subclass(sender: type, **kwargs: Any) -> None:
    """``class_prepared`` receiver: bind a subclass defined after startup.

    Startup classes are covered when the index connects; this catches classes
    created later (dynamically built models, test-defined page types).
    """
    if not apps.models_ready:
        return
    for index_name, (base_model, index_config) in list(_subclass_watch.items()):
        if _is_indexable_subclass(sender, base_model):
            _connect_sender(index_name, index_config, sender, base_model)


def connect_auto_index_signals() -> None:
    """Connect post_save/post_delete signals for every auto-indexed model.

    Called from ``IcvSearchConfig.ready()``. Connects the entries in
    ``ICV_SEARCH_AUTO_INDEX`` and those packages registered with
    :func:`register_auto_index` (settings win on a name clash). Only
    configured models are connected — no global signal hookup.

    Uses ``dispatch_uid`` on every connection so this function is idempotent;
    calling it multiple times (e.g. during test runs with ``override_settings``)
    will replace existing handlers rather than duplicate them.

    When ``on_save`` or ``on_delete`` is ``False`` for an index, any previously
    registered handler for that signal/index combination is explicitly disconnected
    to prevent stale handlers from prior configurations.

    With ``include_subclasses`` set on an entry, every concrete and proxy
    subclass of the model is connected too, including subclasses prepared
    later, so a multi-table or proxy family is indexed under one index.
    """
    global _signals_connected
    _signals_connected = True

    for index_name, index_config in _effective_auto_index_config().items():
        _connect_index(index_name, index_config)
