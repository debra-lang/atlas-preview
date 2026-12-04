#!/usr/bin/env python3
"""Fail the CI job loudly when the weekly AI evaluation did not work. Run AFTER the cycle's results have been committed, so a red run can
never cost scanned items (the cycle itself still exits 0 and commits). Reads data/engine-status.json only; changes nothing.

Exit 1 when: evaluation state is 'failed' or 'blocked-gate'; or 'degraded' with at least half of the attempts failing; or a record has waited
too long to be read (PRIORITY_DAYS, ANY_DAYS, counted from the day the AI was switched on), or records wait and none was read; or an error was recorded that is not on the NOT_RED list. Otherwise exit 0 (warnings are printed for milder problems).
"""
import json, os, sys
from pathlib import Path

BACKLOG_LIMIT = 25       # used only for a status file without the 'backlog' block
PRIORITY_DAYS = 45       # a possible safety, guideline, correction or top-tier record unread through three runs
ANY_DAYS = 120           # any record at all: the backlog needs a decision, it may not simply grow
MAX_DISABLED_DAYS = 45   # three missed runs on the 1st/15th schedule (was 21 days = three weekly runs)
status = json.loads((Path(__file__).resolve().parent.parent / "data" / "engine-status.json").read_text(encoding="utf-8"))
ev = status.get("evaluation")
if not ev:
    print("health: engine-status.json has no 'evaluation' block (older status format) - nothing to check.")
    sys.exit(0)
state, awaiting = ev.get("state"), ev.get("awaitingEvaluation", 0) or 0
attempted, failed = ev.get("attempted", 0) or 0, ev.get("failed", 0) or 0
problems, warnings = [], []
if state == "disabled":
    # Deliberately switched off by the owner: expected, so not a failure and the backlog is expected too. A safety net still fails the run if it stays off too long.
    since = ev.get("disabledSince")
    try:
        from datetime import date
        days = (date.today() - date.fromisoformat(str(since))).days if since else None
    except ValueError:
        days = None
    warnings.append(f"AI evaluation is SWITCHED OFF (engine/eval_settings.json, since {since or 'unknown'}); {awaiting} item(s) are waiting. Scanning continues.")
    if days is not None and days > MAX_DISABLED_DAYS and (status.get("listings") is None or status["listings"].get("failed")):   # with automatic listings running, "AI off" is a deliberate steady state, not something forgotten
        problems.append(f"AI evaluation has been switched off for {days} days (limit {MAX_DISABLED_DAYS}); re-enable it or extend the limit deliberately.")
    awaiting = 0   # backlog is expected while disabled
elif state in ("failed", "blocked-gate"):
    problems.append(f"AI evaluation state is '{state}' ({ev.get('reason') or 'no reason recorded'}).")
elif state == "degraded":
    (problems if attempted and failed * 2 >= attempted else warnings).append(f"AI evaluation degraded: {failed} of {attempted} attempts failed {ev.get('errorClasses')}"
                                                                          + (f"; {ev.get('parseErrors')} answer(s) unusable {ev.get('failureKinds') or ''}" if ev.get("parseErrors") else "") + ".")
# Cost and answer-quality alerts (a run is red only for things that need a decision; everything else is a warning in the log and the digest)
kinds = ev.get("failureKinds") or {}
if kinds.get("truncated"):
    problems.append(f"{kinds['truncated']} AI answer(s) were cut off at the output ceiling; see the plan: raise the ceiling once, or investigate if two or more in one cycle.")
others = sum(n for k, n in kinds.items() if k != "truncated")
if others >= 2:
    problems.append(f"{others} AI answers were unusable in one cycle {kinds}.")
elif others == 1:
    warnings.append(f"1 AI answer was unusable {kinds}; it was held and not retried.")
if ev.get("nearMisses"):
    warnings.append(f"{ev['nearMisses']} AI answer(s) used over 75 % of the output ceiling (largest {ev.get('maxOutputTokens')} tokens).")
bud = ev.get("budget") or {}
us = ev.get("usage") or {}
if bud.get("unsettledUSD"):
    warnings.append(f"${bud['unsettledUSD']} set aside by an interrupted run stays counted as spent this month. The real cost is in the Anthropic console.")
if us.get("failedRequests"):
    warnings.append(f"{us['failedRequests']} failed API request(s) were charged to the budget at their worst case (${us.get('chargedForFailuresUSD')}).")
if ev.get("runShareUSD"):
    warnings.append(f"This run used its share of the budget (${ev['runShareUSD']}); the rest of the queue waits for the next run.")
if bud.get("fraction") is not None:
    if bud["fraction"] >= 1.0:
        problems.append(f"The monthly AI budget is used up: ${bud.get('spentUSD')} of ${bud.get('monthlyUSD')} estimated. Evaluation stays paused until next month or the budget is raised in eval_settings.json.")
    elif bud["fraction"] >= 0.6:
        warnings.append(f"{round(bud['fraction'] * 100)} % of the monthly AI budget is used (${bud.get('spentUSD')} of ${bud.get('monthlyUSD')}).")
if status.get("missingSettings"):     # OFF is the safe reading and the scan is saved, but a deleted settings file is not a state to reach quietly: nothing else would ever say so, and the too-long-off safety net loses its date
    problems.append(f"Settings file(s) missing, so their switches are OFF: {', '.join(status['missingSettings'])}. Restore them in a reviewed commit.")
if status.get("listingsFailed"):      # the scan was saved, and the records are retried next run: a red run, because new listings are not reaching the site
    problems.append("The listing step failed, so this run's new records were not listed; they stay queued and are retried next run. See the errors in data/engine-status.json.")
for s in status.get("sources") or []:      # one failing source is a warning, not a red run: outside sites fail for a day. The watcher follows up if it persists
    if s.get("error"):
        warnings.append(f"Source '{s.get('name')}': {str(s['error'])[:160]}")
NOT_RED = ("failed source verification", "' incomplete", "trial refresh", "AI evaluation")   # counted, retried next run or judged above: a person reads them in the report, and a run is red only for what needs a decision
TRIAL_REFRESH_LIMIT = 5                                                                      # one trial failing is an outside hiccup; this many means the registry path is not working
errors = [str(e) for e in status.get("errors") or []]
for e in errors:
    if "coverage gap" in e or not any(k in e for k in NOT_RED):      # a look-back exceeded, a source or a whole step failed: records may have been missed, so this is a red run, not a footnote
        problems.append(e[:300])
    else:
        warnings.append(e[:300])
if sum("trial refresh" in e for e in errors) >= TRIAL_REFRESH_LIMIT:
    problems.append(f"{sum('trial refresh' in e for e in errors)} tracked trials could not be refreshed.")
bl = ev.get("backlog") or {}
if bl and state != "disabled":
    if bl.get("oldestPriorityUnreadDays", 0) > PRIORITY_DAYS:
        problems.append(f"An important record has waited {bl['oldestPriorityUnreadDays']} days to be read (limit {PRIORITY_DAYS}); {bl.get('priority')} important record(s) wait.")
    if bl.get("oldestUnreadDays", 0) > ANY_DAYS:
        problems.append(f"A record has waited {bl['oldestUnreadDays']} days to be read (limit {ANY_DAYS}); {bl.get('waiting')} wait in all. Decide: read more per run, or close the least important ones openly.")
    if bl.get("waiting") and state == "idle":
        problems.append(f"The AI evaluation is on and {bl['waiting']} record(s) wait, but none was read.")
if bl:
    change = bl.get("changeSinceLastRun")
    warnings.append(f"Unread records: {bl.get('waiting')} ({bl.get('priority')} important), oldest {bl.get('oldestDays')} days" + (f", {change:+d} since the last run" if isinstance(change, int) else "") + ".")
elif awaiting >= BACKLOG_LIMIT:
    problems.append(f"{awaiting} item(s) are awaiting evaluation (limit {BACKLOG_LIMIT}).")
elif awaiting:
    warnings.append(f"{awaiting} item(s) awaiting evaluation.")
nt = status.get("notices") or {}
if nt.get("cited"):
    warnings.append(f"{nt['cited']} correction/retraction notice(s) concern studies cited on this site - see the private held items (no record was changed).")
if nt.get("unresolved"):
    warnings.append(f"{nt['unresolved']} correction/retraction notice(s) could not be matched to an article - check manually (held privately).")
stg = status.get("staged") or {}
if stg.get("pending"):
    warnings.append(f"{stg['pending']} evaluated item(s) are staged for the owner's decision (oldest {stg.get('oldestDays', '?')} day(s)); nothing from them is public.")
last_ok = ev.get("lastEvaluationSuccess", "never recorded")
lines = [f"AI evaluation: state={state}, attempted={attempted}, succeeded={ev.get('succeeded', 0)}, failed={failed}, awaiting={awaiting}, last fully successful evaluation: {last_ok}"]
lines += [f"PROBLEM: {p}" for p in problems] + [f"warning: {w}" for w in warnings]
print("\n".join(lines))
summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a", encoding="utf-8") as f:
        f.write("### Weekly AI evaluation health\n\n" + "\n".join("- " + l for l in lines) + "\n")
for p in problems:
    print(f"::error title=Weekly AI evaluation is not working::{p}")
sys.exit(1 if problems else 0)
