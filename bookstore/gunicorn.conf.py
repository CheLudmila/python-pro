"""Gunicorn reads this file by itself. The number of processes is set by WEB_CONCURRENCY or --workers."""

# Without threads a process waits for one connection at a time. Browsers open connections in advance and send
# nothing, so a single visitor could stop the whole site.
threads = 4

# Threads would also keep a connection open after the answer and drop it in 2 seconds, sometimes just as
# the next request arrives. The client cannot tell whether that request was carried out.
keepalive = 0
