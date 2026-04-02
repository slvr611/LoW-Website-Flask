import os
import logging
import sys
import datetime
from app_core import app, mongo, discord, category_data, json_data
from routes import register_routes
from flask import request, redirect

register_routes(app, mongo, discord)

root_logger = logging.getLogger()
if not root_logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
app.logger.setLevel(logging.INFO)

def mark_stale_jobs():
    now = datetime.datetime.utcnow()
    def mark_jobs(collection_name, label):
        collection = mongo.db[collection_name]
        running = list(collection.find({"status": {"$in": ["queued", "running"]}}))
        for job in running:
            created_at = job.get("created_at") or now
            try:
                duration = (now - created_at).total_seconds()
            except Exception:
                duration = 0
            collection.update_one(
                {"_id": job["_id"]},
                {
                    "$set": {
                        "status": "failed",
                        "finished_at": now,
                        "duration_seconds": duration,
                        "error": f"Server restart detected; {label} marked failed.",
                        "updated_at": now,
                    }
                },
            )
            app.logger.warning(
                "Server restart detected; marked %s job failed job_id=%s",
                label,
                job.get("_id"),
            )
    mark_jobs("tick_jobs", "tick job")
    mark_jobs("trade_tick_jobs", "trade tick")

mark_stale_jobs()

from scheduler import init_scheduler
init_scheduler(app, mongo)

@app.before_request
def before_request():
    if not request.is_secure and not app.debug:
        url = request.url.replace("http://", "https://", 1)
        return redirect(url, code=301)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
