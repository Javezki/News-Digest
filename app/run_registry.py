"""In-memory registry of background manual digest runs.

Public API (used by the web UI endpoints in app/main.py):
- start_run(prompt_id) -> run_id: launches pipeline.run_digest in a daemon
  thread and returns the run id immediately.
- get_run(run_id) -> dict | None: the run record for polling:
    {
        "id": str,
        "prompt_id": int,
        "status": "running" | "done" | "error",
        "events": [{"seq": int, "stage": str, "message": str, "ts": str}],
        "summary_id": int | None,
        "error": str | None,
    }

Design notes:
- In-memory only by design: the runs table already logs final status, and a
  lost run id (e.g. after restart) simply 404s.
- Events are bounded to the last _MAX_EVENTS entries per run.
- A crashing progress callback must never abort the digest: callback
  exceptions are swallowed.
"""

import threading
import uuid
from datetime import datetime, timezone

from app import pipeline

_MAX_EVENTS = 200

_lock = threading.Lock()
_runs: dict[str, dict] = {}


def _emit(record: dict, stage: str, message: str) -> None:
    """Append one bounded progress event under the global lock."""
    with _lock:
        seq = record["events"][-1]["seq"] + 1 if record["events"] else 1
        record["events"].append({
            "seq": seq,
            "stage": stage,
            "message": str(message),
            "ts": datetime.now(timezone.utc).isoformat(),
        })
        if len(record["events"]) > _MAX_EVENTS:
            del record["events"][: len(record["events"]) - _MAX_EVENTS]


def _safe_progress(record: dict):
    """Wrap the record emitter so UI-side callback errors can't break the run."""
    def progress(stage: str, message: str) -> None:
        try:
            _emit(record, stage, message)
        except Exception:
            pass
    return progress


def _body(record: dict, prompt_id: int) -> dict:
    """Run pipeline.run_digest to completion, recording the outcome."""
    try:
        result = pipeline.run_digest(prompt_id, progress=_safe_progress(record))
    except Exception as exc:
        with _lock:
            record["status"] = "error"
            record["error"] = f"{type(exc).__name__}: {exc}"
        _emit(record, "error", f"{type(exc).__name__}: {exc}")
        return
    with _lock:
        record["status"] = "done"
        record["summary_id"] = result.get("summary_id")


def start_run(prompt_id: int) -> str:
    """Launch a background digest run and return its run id immediately."""
    run_id = uuid.uuid4().hex
    record = {
        "id": run_id,
        "prompt_id": prompt_id,
        "status": "running",
        "events": [],
        "summary_id": None,
        "error": None,
    }
    with _lock:
        _runs[run_id] = record
    thread = threading.Thread(target=_body, args=(record, prompt_id), daemon=True)
    thread.start()
    return run_id


def get_run(run_id: str) -> dict | None:
    """Snapshot of the run record (events list included), or None if unknown."""
    with _lock:
        record = _runs.get(run_id)
        if record is None:
            return None
        return {
            "id": record["id"],
            "prompt_id": record["prompt_id"],
            "status": record["status"],
            "events": list(record["events"]),
            "summary_id": record["summary_id"],
            "error": record["error"],
        }