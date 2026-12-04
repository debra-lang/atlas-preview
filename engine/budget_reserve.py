#!/usr/bin/env python3
"""Tinnitus Evidence - set the run's AI money aside BEFORE any paid call, so an interrupted run can never hide what it spent.

The usage ledger was written only at the end of a run. A run that was stopped, crashed, or failed a later step lost its line, and the next run would have started from a total that was too low.
Now the workflow runs this first, commits the ledger and pushes it. If the run then dies, its whole reservation stays counted until the month ends. If it finishes, the cycle replaces the reservation with the real cost.
  * The reservation is the run's share (budget.perRunUSD), or what is left of the month if that is less. Nothing left, AI off, or a damaged ledger: no reservation, and the evaluator then spends nothing.
  * Only a reservation the repository accepted counts: the workflow drops the line again when the push is refused.
  * One line per run attempt, so running this twice reserves once, and a re-run never borrows the earlier attempt's money.

Usage (in the workflow):  python engine/budget_reserve.py      Prints 'reserved' or 'none'. Reads and writes engine/usage-ledger.json only; calls nothing."""
import json, os, sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate_queue, state_files   # noqa: E402


def reserve(root=None, today=None):
    """The reservation made for this run (USD), or None."""
    root = Path(root or evaluate_queue.ROOT)
    key = evaluate_queue.run_key()
    try:
        settings = state_files.read(root / "engine" / "eval_settings.json", None)
    except state_files.DamagedFile:
        return None                                              # the cycle's own check stops the run and names the file
    if not key or not isinstance(settings, dict) or settings.get("enabled") is not True:
        return None
    path = root / "engine" / "usage-ledger.json"
    spent = evaluate_queue.month_spent_usd(today)                # leaves out this run's own reservation, and only that
    if spent is None:
        return None
    if evaluate_queue.my_reservation() is not None:
        return evaluate_queue.my_reservation()
    monthly = evaluate_queue.load_budget()
    usd = int(min(evaluate_queue.load_run_share(monthly), monthly - spent) * 10000) / 10000      # rounded down: never a fraction of a cent over
    if usd <= 0:
        return None
    ledger = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"runs": []}
    ledger["runs"].append({"date": today or date.today().isoformat(), "runId": key, "state": "reserved", "estimatedCostUSD": usd})
    path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    return usd


if __name__ == "__main__":
    print("none" if reserve() is None else "reserved")
