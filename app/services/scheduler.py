import logging

from apscheduler.schedulers.background import BackgroundScheduler

from app.config import settings
from app.database import SessionLocal
from app.services.booking_service import expire_stale_holds

logger = logging.getLogger(__name__)

scheduler = BackgroundScheduler(timezone=settings.APP_TIMEZONE)


def expire_holds_job() -> None:
    """Background task that runs every minute to release expired slot holds."""
    db = SessionLocal()
    try:
        count = expire_stale_holds(db)
        if count > 0:
            logger.info("Expired %s stale booking hold(s)", count)
    except Exception:
        logger.exception("Error while expiring stale holds")
        db.rollback()
    finally:
        db.close()


def start_scheduler() -> None:
    """Start the in-process APScheduler job if not already running."""
    if not scheduler.running:
        scheduler.add_job(
            expire_holds_job,
            trigger="interval",
            minutes=1,
            id="expire_holds_job",
            replace_existing=True,
            max_instances=1,
        )
        scheduler.start()
        logger.info("APScheduler hold-expiry job started")


def shutdown_scheduler() -> None:
    """Stop APScheduler cleanly when the FastAPI app shuts down."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("APScheduler stopped")
