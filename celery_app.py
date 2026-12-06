import os
from celery import Celery
from dotenv import load_dotenv

load_dotenv()

# Redis URL (Memurai default port is 6379, same as Redis)
# If you set a password in Memurai, use: redis://:password@localhost:6379/0
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

app = Celery(
    "ad_checker_tasks",
    broker=REDIS_URL,
    backend=REDIS_URL, # Stores task results/states
    include=["services"] # Where our tasks live
)

# Optional configuration
app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Europe/Bratislava",
    enable_utc=True,
    # This helps with Windows compatibility issues if they arise
    worker_prefetch_multiplier=1,
)

if __name__ == "__main__":
    app.start()
