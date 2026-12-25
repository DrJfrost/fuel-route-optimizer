"""Gunicorn settings for the container (overridable through environment variables)."""

import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
# Requests mostly wait on the routing API, so threads give cheap concurrency per process.
workers = int(os.environ.get("WEB_CONCURRENCY", min(4, multiprocessing.cpu_count())))
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
# Worst case upstream: 2 geocodes + 2 routing attempts at HTTP_TIMEOUT_SECONDS (10 s) each.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 20
keepalive = 5
max_requests = 2000
max_requests_jitter = 200
# Import Django/numpy/scipy once in the master; workers share those pages copy-on-write.
preload_app = True
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
# Runtime control via `gunicornc` (gunicorn >= 25.1). The default lives in $HOME, which is the
# read-only app directory for the non-root container user, so keep the socket in /tmp.
control_socket = os.environ.get("GUNICORN_CONTROL_SOCKET", "/tmp/gunicorn.ctl")  # noqa: S108


def post_fork(server, worker):
    """Warm the station index so a worker's first request does not pay for building it."""
    from django.db import connections

    connections.close_all()  # never share a connection inherited from the master
    try:
        from apps.stations.index import get_station_index

        server.log.info("Worker %s: station index ready (%d stations)", worker.pid, len(get_station_index()))
    except Exception as exc:  # warming is best-effort: the app still builds the index lazily
        server.log.warning("Worker %s: could not warm station index: %s", worker.pid, exc)
