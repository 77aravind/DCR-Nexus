"""Celery application configured with Redis broker/backend."""

from __future__ import annotations

from celery import Celery

from backend.core.config import get_backend_settings


def create_celery_app() -> Celery:
    cfg = get_backend_settings()
    app = Celery(
        "dcr_nexus_workers",
        broker=cfg.celery_broker_url,
        backend=cfg.celery_result_backend,
        include=["backend.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_always_eager=cfg.celery_task_always_eager,
        task_eager_propagates=True,
    )
    return app


celery_app = create_celery_app()
