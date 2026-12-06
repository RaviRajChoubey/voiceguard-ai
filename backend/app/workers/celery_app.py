"""Celery application configuration supporting Redis production workers and eager local mode."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

broker = "memory://" if settings.celery_task_always_eager else settings.celery_broker_url
backend = "cache+memory://" if settings.celery_task_always_eager else settings.celery_result_backend

celery_app = Celery(
    "voiceguard",
    broker=broker,
    backend=backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_always_eager=settings.celery_task_always_eager,
    task_eager_propagates=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=4,
    task_default_queue="voiceguard_analysis",
)
