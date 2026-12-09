# Live updates

The web interface updates without reloading: run progress and statistics, sensor charts and GPU throttling during a run, host online and offline, outages and power cycles, queued and running jobs, new results in tables and new dots on the trade-off chart.

## How it works

Every change is written as a row in `events`. A database trigger sends `NOTIFY`, the server reads the new rows and pushes them to browsers over one server-sent event stream. Pages react by reloading just the data they show, at most about once every 0.7 seconds.

- **Nothing is missed.** Every time the stream connects (first load or after a drop) each page refreshes once, and the browser resends the last event it saw so the server replays anything in between.
- **Slow clients.** A browser that cannot keep up is told to reload its data instead of silently losing a change.
- **Your place is kept.** Filters, selection, sorting, scroll position and page are never reset by an update. On the Runs page new results are counted and offered ("3 updates available: show") rather than moving rows while you read. New dots on the chart pulse briefly (or are outlined when reduced motion is requested).
- **Pause.** The **Pause** button in the header holds updates back and counts them; **Resume** applies them.
- **Status.** The header shows Live, Paused or Reconnecting. After a server restart the page reconnects by itself.

## Restarting the server

A restart ends open event streams within a few seconds (graceful shutdown is capped). Browsers reconnect and refresh. Agents reconnect with back-off and replay what they spooled.

## For API users

The same stream is at `GET /api/events` (`text/event-stream`). Send `Last-Event-ID` or `?last_id=` to replay from a point. Add `?token=` when the server needs a token, because `EventSource` cannot set headers.
