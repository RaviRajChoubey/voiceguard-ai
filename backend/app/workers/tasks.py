"""Celery asynchronous tasks with retry handling and failure auditing."""

from sqlalchemy import select

from app.core.logging import get_logger
from app.database.session import SessionLocal
from app.models.audit import ProcessingError
from app.models.call import CallRecord
from app.services.analysis_service import analyze_call_record
from app.services.audit_service import append_audit_event
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(
    bind=True,
    name="voiceguard.analyze_call",
    max_retries=3,
    default_retry_delay=5,
)
def analyze_call_task(
    self, call_record_id: str, enable_llm: bool = True, force_reanalyze: bool = False
) -> dict:
    """Analyze a single ingested CallRecord asynchronously with bounded retries."""
    db = SessionLocal()
    try:
        call = analyze_call_record(
            db,
            call_record_id,
            enable_llm=enable_llm,
            actor="celery-worker",
            force_reanalyze=force_reanalyze,
        )
        db.commit()
        return {
            "call_id": call.call_id,
            "record_id": call.id,
            "status": call.processing_status,
            "risk_score": call.risk_score,
        }
    except Exception as exc:
        db.rollback()
        retry_num = int(getattr(self.request, "retries", 0))
        logger.error(
            "Call analysis task failed",
            extra={"call_id": call_record_id},
            exc_info=exc,
        )
        # Record failure diagnostics cleanly
        try:
            call = db.execute(
                select(CallRecord).where(CallRecord.id == call_record_id)
            ).scalar_one_or_none()
            if call is not None:
                call.retry_count = retry_num + 1
                call.error_message = f"{type(exc).__name__}: {exc}"
                if retry_num >= self.max_retries:
                    call.processing_status = "FAILED"
                db.add(
                    ProcessingError(
                        call_record_id=call.id,
                        call_id=call.call_id,
                        stage="celery_worker",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        retry_attempt=retry_num + 1,
                        resolved=False,
                    )
                )
                append_audit_event(
                    db,
                    event_type="PROCESSING_ERROR",
                    entity_type="call_record",
                    entity_id=call.id,
                    call_id=call.call_id,
                    actor="celery-worker",
                    payload={"error": str(exc), "retry_attempt": retry_num + 1},
                )
                db.commit()
        except Exception:
            db.rollback()

        if retry_num < self.max_retries and not celery_app.conf.task_always_eager:
            raise self.retry(exc=exc, countdown=min(60, 2 ** retry_num * 2))
        raise
    finally:
        db.close()
