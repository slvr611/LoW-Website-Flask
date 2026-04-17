import datetime
import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

_scheduler = None

ALL_TICKS = {"season", "resource", "population", "prosperity", "building", "military", "movement", "command", "trade", "migration"}


def run_auto_tick(app, mongo):
    """Run the daily auto tick unless the game is paused or one already ran today."""
    with app.app_context():
        settings = mongo.db.global_modifiers.find_one({}) or {}
        if settings.get("game_paused"):
            logger.info("Auto tick skipped: game is paused.")
            return

        today_start = datetime.datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        existing = mongo.db.tick_jobs.find_one({
            "auto": True,
            "created_at": {"$gte": today_start},
        })
        if existing:
            logger.info("Auto tick skipped: already ran today (job_id=%s).", existing["_id"])
            return

        from routes.map_routes import run_tick_job

        job_doc = {
            "status": "queued",
            "created_at": datetime.datetime.utcnow(),
            "requested_by": "auto",
            "selected": list(ALL_TICKS),
            "auto": True,
        }
        result = mongo.db.tick_jobs.insert_one(job_doc)
        logger.info("Auto tick job created: job_id=%s", result.inserted_id)

        thread = threading.Thread(
            target=run_tick_job,
            args=(app, result.inserted_id, ALL_TICKS, "auto"),
            daemon=True,
        )
        thread.start()


def init_scheduler(app, mongo):
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler

    with app.app_context():
        settings = mongo.db.global_modifiers.find_one({}) or {}

    hour = settings.get("auto_tick_hour", 0)
    minute = settings.get("auto_tick_minute", 0)

    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(
        run_auto_tick,
        CronTrigger(hour=hour, minute=minute),
        args=[app, mongo],
        id="daily_tick",
        replace_existing=True,
    )
    _scheduler.start()
    logger.info("Scheduler started. Daily tick at %02d:%02d UTC.", hour, minute)
    return _scheduler


def get_scheduler():
    return _scheduler


def reschedule_tick(hour, minute):
    """Update the cron trigger for the daily tick job."""
    if not _scheduler:
        return
    _scheduler.reschedule_job(
        "daily_tick",
        trigger=CronTrigger(hour=hour, minute=minute),
    )
    logger.info("Daily tick rescheduled to %02d:%02d UTC.", hour, minute)
