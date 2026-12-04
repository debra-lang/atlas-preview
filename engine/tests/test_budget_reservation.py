"""Offline tests for the budget reservation (engine/budget_reserve.py): the $20 month must hold when runs are interrupted, requests fail, or retries are billed. No network, no API key, no paid call:
a fake service keeps its own bill, and the test compares that bill with the cap. Run:  python -m unittest discover -s engine/tests -v"""
import importlib.util, json, os, random, re, shutil, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402,F401
from common import run_scenario, pubmed_item  # noqa: E402
from test_cost_options import Sandbox, _msg, _usage  # noqa: E402
from test_cost_controls import SETTINGS, sdk_with, time_month, write_ledger  # noqa: E402

ENGINE = Path(__file__).resolve().parent.parent
REPO = ENGINE.parent
BUDGET = {"monthlyUSD": 20, "perRunUSD": 10, "requireReservation": True}
ON = {**SETTINGS, "limitPerRun": 100, "budget": BUDGET}


class Killed(BaseException):
    """The job is stopped: nothing after this line runs, and nothing on the runner's disk survives except what was pushed."""


def env(run="1", attempt="1"):
    return mock.patch.dict(os.environ, {"GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": attempt})


def reserver(sb):
    """budget_reserve loaded from the sandbox, bound to the sandbox's evaluator."""
    spec = importlib.util.spec_from_file_location("budget_reserve_sandbox", sb.tmp / "engine" / "budget_reserve.py")
    m = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"evaluate_queue": sb.eq}):
        spec.loader.exec_module(m)
    return m


def ledger(sb):
    p = sb.tmp / "engine" / "usage-ledger.json"
    return json.loads(p.read_text(encoding="utf-8"))["runs"] if p.exists() else []


class Case(unittest.TestCase):
    def box(self, settings=ON, n=3):
        sb = Sandbox(settings, n_items=n)
        self.addCleanup(sb.close)
        return sb


class Reserve(Case):
    def test_it_reserves_the_run_share_once(self):
        sb = self.box()
        with env():
            m = reserver(sb)
            self.assertEqual((m.reserve(), m.reserve()), (10.0, 10.0))
        self.assertEqual([(r["estimatedCostUSD"], r["state"], r["runId"]) for r in ledger(sb)], [(10.0, "reserved", "1.1")])

    def test_it_reserves_only_what_is_left_of_the_month(self):
        sb = self.box()
        write_ledger(sb, [{"date": time_month(), "estimatedCostUSD": 13.5}])
        with env():
            self.assertEqual(reserver(sb).reserve(), 6.5)

    def test_it_never_rounds_up(self):
        sb = self.box()
        write_ledger(sb, [{"date": time_month(), "estimatedCostUSD": 13.33338}])
        with env():
            self.assertLessEqual(reserver(sb).reserve() + 13.33338, 20.0)

    def test_nothing_is_reserved_when_it_must_not_be(self):
        for name, settings, runs, e in (("off", {**ON, "enabled": False}, [], True), ("enabled is a word", {**ON, "enabled": "true"}, [], True), ("month used up", ON, [{"date": time_month(), "estimatedCostUSD": 20}], True),
                                        ("not in Actions", ON, [], False)):
            with self.subTest(name):
                sb = self.box(settings)
                write_ledger(sb, runs)
                before = ledger(sb)
                with (env() if e else mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "", "GITHUB_RUN_ATTEMPT": ""})):
                    self.assertIsNone(reserver(sb).reserve())
                self.assertEqual(ledger(sb), before)

    def test_a_damaged_ledger_or_settings_file_reserves_nothing_and_is_left_alone(self):
        for rel in ("usage-ledger.json", "eval_settings.json"):
            sb = self.box()
            (sb.tmp / "engine" / rel).write_text("{broken", encoding="utf-8")
            with env():
                self.assertIsNone(reserver(sb).reserve())
            self.assertEqual((sb.tmp / "engine" / rel).read_text(encoding="utf-8"), "{broken")

    def test_a_rerun_does_not_borrow_the_earlier_attempts_money(self):
        sb = self.box()
        with env("1", "1"):
            reserver(sb).reserve()
        with env("1", "2"):
            self.assertEqual(reserver(sb).reserve(), 10.0)
        with env("2", "1"):
            self.assertIsNone(reserver(sb).reserve())                 # two dead runs hold the whole month
        self.assertEqual(sum(r["estimatedCostUSD"] for r in ledger(sb)), 20.0)

    def test_last_months_dead_reservation_does_not_count(self):
        sb = self.box()
        write_ledger(sb, [{"date": "2026-01-15", "runId": "9.1", "state": "reserved", "estimatedCostUSD": 10.0}])
        with env():
            self.assertEqual(reserver(sb).reserve(today="2026-02-01"), 10.0)


class Evaluator(Case):
    def test_without_a_reservation_nothing_is_called_not_even_the_connection_test(self):
        sb = self.box()
        sdk = sdk_with(lambda *a: self.fail("a paid call was made"))
        sdk.module().Anthropic
        made = []
        real = sdk.Anthropic
        sdk.Anthropic = lambda *a, **k: types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **kw: made.append(kw)), _=real)
        with env():
            n, why = sb.run(sdk)
        self.assertEqual((n, made, sb.eq.LAST_RUN["fatal"]), (0, [], "budget"))
        self.assertIn("was not saved", why)
        self.assertTrue(all(not i.get("evalAttempts") for i in sb.queue()["items"]))

    def test_outside_actions_a_required_reservation_also_stops_it(self):
        sb = self.box()
        with mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "", "GITHUB_RUN_ATTEMPT": ""}):
            self.assertEqual(sb.run(sdk_with(lambda *a: self.fail("called")))[0], 0)

    def test_a_typo_in_the_switch_means_required(self):
        sb = self.box()
        for v, want in ((True, True), (False, False), ("false", True), (0, True), (None, True), ("", True)):
            (sb.tmp / "engine" / "eval_settings.json").write_text(json.dumps({**SETTINGS, "budget": {"monthlyUSD": 20, "requireReservation": v}}), encoding="utf-8")
            self.assertIs(sb.eq.reservation_required(), want, v)
        (sb.tmp / "engine" / "eval_settings.json").write_text("broken", encoding="utf-8")
        self.assertIs(sb.eq.reservation_required(), True)

    def test_its_own_reservation_is_not_counted_against_it_but_another_runs_is(self):
        sb = self.box()
        write_ledger(sb, [{"date": time_month(), "runId": "1.1", "state": "reserved", "estimatedCostUSD": 10.0}, {"date": time_month(), "runId": "7.1", "state": "reserved", "estimatedCostUSD": 4.0}])
        with env():
            self.assertEqual((sb.eq.month_spent_usd(), sb.eq.my_reservation(), sb.eq.unsettled_usd()), (4.0, 10.0, 4.0))
            self.assertEqual(sb.eq.budget_status(extra=1.0), {"monthlyUSD": 20.0, "spentUSD": 5.0, "fraction": 0.25, "unsettledUSD": 4.0})
        with env("2"):
            self.assertEqual((sb.eq.month_spent_usd(), sb.eq.my_reservation()), (14.0, None))

    def test_a_finished_run_can_never_pass_as_a_reservation(self):
        sb = self.box()
        write_ledger(sb, [{"date": time_month(), "runId": "1.1", "estimatedCostUSD": 10.0}])
        with env():
            self.assertEqual((sb.eq.month_spent_usd(), sb.eq.my_reservation()), (10.0, None))

    def test_a_nonsense_reservation_is_no_reservation(self):
        for v in (0, -5, 1e9, "ten", None):
            sb = self.box(n=0)
            write_ledger(sb, [{"date": time_month(), "runId": "1.1", "state": "reserved", "estimatedCostUSD": v}])
            with env():
                self.assertIsNone(sb.eq.my_reservation(), v)

    def test_a_run_never_spends_more_than_it_set_aside(self):
        sb = self.box(n=6)
        write_ledger(sb, [{"date": time_month(), "runId": "1.1", "state": "reserved", "estimatedCostUSD": 1.0}])
        sdk = sdk_with(lambda kw, iid, n: _msg(iid, _usage(1000, 8000)))
        with env():
            sb.run(sdk)
        self.assertGreater(len(sdk.calls), 1)
        self.assertLessEqual(sb.eq.LAST_RUN["costUSD"], 1.0)
        self.assertEqual(sb.eq.LAST_RUN["runShareUSD"], 1.0)


class SpendLimit(Case):
    LIMIT = "You have reached your specified API usage limits. You will regain access on 2027-02-01 at 00:00 UTC."

    def test_the_anthropic_limit_stops_the_run_at_once_and_no_record_is_blamed(self):
        sb = self.box({**SETTINGS, "limitPerRun": 100}, n=5)
        Status = sys.modules["test_cost_options"]._Status

        def reply(kw, iid, n):
            if n >= 3:
                raise Status(400, self.LIMIT)
            return _msg(iid, _usage(1000, 500))
        sdk = sdk_with(reply)
        n, why = sb.run(sdk)
        self.assertEqual((n, len(sdk.calls), sb.eq.LAST_RUN["fatal"]), (2, 3, "billing"))
        self.assertEqual([i.get("evalAttempts") or 0 for i in sb.queue()["items"] if not i.get("evaluation")], [0, 0, 0])

    def test_a_connection_test_that_fails_is_charged_too(self):
        sb = self.box({**SETTINGS}, n=0)
        sb.eq._record()
        sdk = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **k: (_ for _ in ()).throw(OSError("lost"))))
        self.assertIsNone(sb.eq.preflight(sdk, types.SimpleNamespace(APIStatusError=ValueError)))
        self.assertEqual(sb.eq.LAST_RUN["costUSD"], sb.eq.PREFLIGHT_WORST_USD)


class Cycle(unittest.TestCase):
    """The real weekly cycle: what the ledger holds afterwards."""
    LINE = {"date": time_month(), "runId": "1.1", "state": "reserved", "estimatedCostUSD": 10.0}

    def run_it(self, **kw):
        with env():
            return run_scenario({"queue": [pubmed_item(910011, "A routine tinnitus trial A")], "settings": {"enabled": True, "mode": "staged", "limitPerRun": 10, "budget": BUDGET}, "runs": [{}], "ledgerBefore": {"runs": [self.LINE]}, **kw})["runs"][0]

    def test_a_finished_run_replaces_its_reservation_with_its_real_cost(self):
        r = self.run_it(apiErrors={"pubmed-910011": 529})
        lines = r["ledger"]["runs"]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0].get("state"), lines[0]["runId"], lines[0]["attempted"]), (None, "1.1", 1))
        self.assertTrue(0.4 < lines[0]["estimatedCostUSD"] < 1.0, lines)
        self.assertEqual(r["status"]["evaluation"]["budget"]["spentUSD"], lines[0]["estimatedCostUSD"])
        self.assertNotIn("unsettledUSD", r["status"]["evaluation"]["budget"])

    def test_a_run_that_called_nothing_gives_the_money_back(self):
        self.assertEqual(self.run_it(queue=[])["ledger"]["runs"], [])

    def test_an_earlier_interrupted_run_stays_counted_and_is_reported(self):
        other = {**self.LINE, "runId": "0.1"}
        r = self.run_it(ledgerBefore={"runs": [other, self.LINE]}, apiErrors={"pubmed-910011": 529})      # two failed tries, charged
        self.assertIn(other, r["ledger"]["runs"])
        self.assertEqual(r["status"]["evaluation"]["budget"]["unsettledUSD"], 10.0)
        self.assertGreater(r["status"]["evaluation"]["budget"]["spentUSD"], 10.0)

    def test_with_the_switch_off_nothing_is_written(self):
        with env():
            r = run_scenario({"queue": [], "settings": {"enabled": False, "budget": BUDGET}, "runs": [{}]})["runs"][0]
        self.assertEqual(r["ledger"]["runs"], [])


class Simulation(Case):
    """A month of bad luck: the fake service bills every request it received, whether or not the answer arrived. Its bill, not our ledger, must stay under the cap."""

    def month(self, seed):
        rng = random.Random(seed)
        sb = self.box(n=60)
        sb.eq.MAX_ITEM_ATTEMPTS = 99
        bill, pushed = [0.0], []                                        # pushed = the ledger as the repository holds it
        Status = sys.modules["test_cost_options"]._Status

        def answer(kw, iid, n):
            out = rng.choice((1500, 4000, 8000))
            cost = (1000 * 5 + out * 25) / 1e6
            luck = rng.random()
            if luck < 0.03:
                bill[0] += cost
                raise Killed()                                          # stopped mid-call, after the service did the work
            if luck < 0.12:
                bill[0] += cost                                         # billed, but the answer never came
                raise Status(529) if rng.random() < 0.5 else Exception("connection lost")
            bill[0] += cost
            return _msg(iid, _usage(1000, out) if rng.random() > 0.1 else None)

        runs = 0
        for run in range(1, 9):                                          # far more runs than a month has: re-runs and manual starts included
            (sb.tmp / "engine" / "usage-ledger.json").write_text(json.dumps({"runs": pushed}), encoding="utf-8")      # a fresh checkout
            with env(str(run)):
                if reserver(sb).reserve() is not None:
                    if rng.random() < 0.1:                               # the push was refused: the workflow drops the line
                        (sb.tmp / "engine" / "usage-ledger.json").write_text(json.dumps({"runs": pushed}), encoding="utf-8")
                    else:
                        pushed = ledger(sb)
                try:
                    sdk = sdk_with(answer)
                    sb.run(sdk, limit=40)
                    runs += bool(sdk.calls)
                    crashed = rng.random() < 0.2                         # a later step failed, so the results were never committed
                except Killed:
                    runs += 1
                    crashed = True
                if not crashed:
                    key = sb.eq.run_key()
                    pushed = [r for r in pushed if not sb.eq.is_reservation(r, key)]
                    if sb.eq.LAST_RUN.get("attempted"):
                        pushed.append({"date": time_month(), "runId": key, "estimatedCostUSD": sb.eq.LAST_RUN["costUSD"]})
            q = sb.queue()
            for it in q["items"]:
                for k in ("evaluation", "evalAttempts"):
                    it.pop(k, None)                                      # the queue never runs dry
            (sb.tmp / "data/review-queue/queue.json").write_text(json.dumps(q), encoding="utf-8")
        counted = sum(r["estimatedCostUSD"] for r in pushed)
        return bill[0], counted, runs

    def test_the_real_bill_never_passes_the_cap_or_the_count(self):
        seen = [self.month(seed) for seed in range(12)]
        for bill, counted, _ in seen:
            self.assertLessEqual(bill, 20.0)
            self.assertLessEqual(counted, 20.0 + 1e-6)
            self.assertLessEqual(bill, counted + 1e-6)                   # the count never falls short of the bill
        self.assertTrue(any(b > 5 for b, _, _ in seen) and any(n >= 3 for _, _, n in seen), seen)      # the simulation really spends


@unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "bash and git needed")
class WorkflowStep(unittest.TestCase):
    """The exact shell text of the workflow step, run against a throwaway repository."""

    def step(self):
        y = (REPO / ".github/workflows/weekly.yml").read_text(encoding="utf-8")
        m = re.search(r"- name: Set this run's AI budget aside[^\n]*\n(?:        env:\n(?:          .*\n)+)?        run: \|\n((?:          .*\n)+)", y)
        return "\n".join(l[10:] for l in m.group(1).splitlines()) + "\n", y

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="te-res-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.git("init", "-q", "--bare", "-b", "main", "origin.git", cwd=self.d)
        self.git("clone", "-q", "origin.git", "seed", cwd=self.d)
        seed = self.d / "seed"
        shutil.copytree(ENGINE, seed / "engine", ignore=shutil.ignore_patterns("tests", "__pycache__"))
        (seed / "engine" / "eval_settings.json").write_text(json.dumps(ON), encoding="utf-8")
        (seed / "data").mkdir()
        shutil.copytree(REPO / "data" / "review-queue", seed / "data" / "review-queue", ignore=shutil.ignore_patterns("*.enc"))
        self.commit(seed)

    def git(self, *a, cwd):
        return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout

    def commit(self, repo):
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-q", "-m", "x", cwd=repo)
        self.git("push", "-q", "origin", "HEAD:main", cwd=repo)

    def checkout(self, name):
        self.git("clone", "-q", "--depth", "1", (self.d / "origin.git").as_uri(), name, cwd=self.d)
        return self.d / name

    def run_step(self, repo, run="1", key="true"):
        shim = self.d / "bin"
        shim.mkdir(exist_ok=True)
        (shim / "python").write_text(f'#!/bin/bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
        (shim / "python").chmod(0o755)
        e = {**os.environ, "GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": "1", "OWNER_KEY_PRESENT": key, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        script = self.d / "step.sh"
        script.write_text(f'export PATH="$(cd "{shim.as_posix()}" && pwd):$PATH"\n' + self.step()[0], encoding="utf-8", newline="\n")
        return subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-eo", "pipefail", script.as_posix()], cwd=repo, env=e, capture_output=True, text=True, encoding="utf-8")

    def remote(self):
        try:
            return json.loads(self.git("show", "main:engine/usage-ledger.json", cwd=self.d / "origin.git"))["runs"]
        except subprocess.CalledProcessError:
            return []

    def test_the_reservation_reaches_the_repository_before_anything_else(self):
        c = self.checkout("a")
        p = self.run_step(c)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([(r["runId"], r["state"], r["estimatedCostUSD"]) for r in self.remote()], [("1.1", "reserved", 10.0)])
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no", cwd=c).strip(), "")
        # the results can still be pushed at the end of the run, from the same checkout
        (c / "data" / "x.json").write_text("{}", encoding="utf-8")
        self.commit(c)

    def test_a_refused_push_leaves_no_reservation_and_does_not_stop_the_run(self):
        c = self.checkout("a")
        (self.d / "seed" / "other.txt").write_text("someone else pushed", encoding="utf-8")
        self.commit(self.d / "seed")
        p = self.run_step(c)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("could not be saved", p.stdout)
        self.assertEqual(self.remote(), [])
        self.assertFalse((c / "engine" / "usage-ledger.json").exists())

    def test_with_the_ai_off_nothing_is_committed(self):
        seed = self.d / "seed"
        (seed / "engine" / "eval_settings.json").write_text(json.dumps({**ON, "enabled": False}), encoding="utf-8")
        self.commit(seed)
        c = self.checkout("a")
        head = self.git("rev-parse", "HEAD", cwd=c)
        self.assertEqual(self.run_step(c).returncode, 0)
        self.assertEqual((self.git("rev-parse", "HEAD", cwd=c), self.remote()), (head, []))

    def test_a_crash_in_the_step_reserves_nothing_and_does_not_stop_the_run(self):
        c = self.checkout("a")
        (c / "engine" / "evaluate_queue.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
        p = self.run_step(c)
        self.assertEqual((p.returncode, self.remote()), (0, []), p.stdout + p.stderr)

    def test_without_the_owners_key_nothing_is_set_aside_and_the_run_goes_on(self):
        for i, key in enumerate(("false", "")):
            c = self.checkout(f"k{i}")
            p = self.run_step(c, key=key)
            self.assertEqual((p.returncode, self.remote()), (0, []), p.stdout + p.stderr)
            self.assertIn("STATE_KEY_2 secret is missing", p.stdout)

    def test_only_the_ledger_is_committed(self):
        c = self.checkout("a")
        (c / "data" / "review-queue" / "held.json").write_text("private", encoding="utf-8")
        self.run_step(c)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD", cwd=c).split(), ["engine/usage-ledger.json"])

    def test_the_step_comes_after_the_keys_are_proven_and_before_the_cycle_and_holds_no_secret(self):
        text, y = self.step()
        self.assertEqual(y.count("secrets.STATE_KEY_2 != ''"), 1)                          # a yes or no, never a key
        self.assertLess(y.index("Restore private staged-review store"), y.index("Set this run's AI budget aside"))     # a key that does not open the file stops the run before money is set aside
        self.assertLess(y.index("Set this run's AI budget aside"), y.index("python engine/weekly_cycle.py"))
        self.assertNotIn("secrets", text)


class OwnerKey(unittest.TestCase):
    """AI results are locked with the owner's key; the older held records keep theirs. The exact shell text of the steps, with made-up keys."""

    def steps(self):
        y = (REPO / ".github/workflows/weekly.yml").read_text(encoding="utf-8")
        return {n: (k, "\n".join(l[10:] for l in b.splitlines()) + "\n") for n, k, b in
                re.findall(r"- name: ((?:Restore|Protect) private [^\n]*)\n        env:\n          STATE_KEY: \$\{\{ secrets\.(\w+) \}\}[^\n]*\n        run: \|\n((?:          .*\n)+)", y)}

    KEYS = {"STATE_KEY": "made-up-held-key-0123456789abcdef", "STATE_KEY_2": "made-up-owner-key-0123456789abcdef"}

    def run_step(self, d, name):
        shim = d / "bin"
        shim.mkdir(exist_ok=True)
        (shim / "python").write_text(f'#!/bin/bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
        (shim / "python").chmod(0o755)
        k, text = self.steps()[name]
        (d / "s.sh").write_text(f'export PATH="$(cd "{shim.as_posix()}" && pwd):$PATH"\n' + text, encoding="utf-8", newline="\n")
        return subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-eo", "pipefail", (d / "s.sh").as_posix()], cwd=d, env={**os.environ, "STATE_KEY": self.KEYS[k]}, capture_output=True, text=True)

    @unittest.skipUnless(shutil.which("openssl") and shutil.which("bash"), "openssl or bash not available")
    def test_the_last_guard_refuses_a_public_ai_answer_and_never_drops_saved_results(self):
        name, good = "Protect private staged-review store (never commit plaintext)", '{"items": []}'
        for label, queue, staged, passes in (("clean", good, good, True), ("no AI file, none saved", good, None, True), ("AI answer in the queue", '{"items": [{"id": "x", "evaluation": {}}]}', good, False),
                                             ("AI input in the queue", '{"items": [{"id": "x", "evalInput": {}}]}', good, False), ("queue unreadable", "{", good, False), ("AI file unreadable", good, "{", False), ("saved results not written back", good, "absent", False)):
            d = Path(tempfile.mkdtemp(prefix="te-guard-"))
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
            q = d / "data" / "review-queue"
            q.mkdir(parents=True)
            (q / "queue.json").write_text(queue, encoding="utf-8")
            saved = label not in ("clean", "no AI file, none saved")
            if saved:
                (q / "staged.json.enc").write_text("saved results", encoding="utf-8")
            if staged not in (None, "absent"):
                (q / "staged.json").write_text(staged, encoding="utf-8")
            p = self.run_step(d, name)
            self.assertEqual(p.returncode == 0, passes, label + p.stdout + p.stderr)
            if saved:
                self.assertEqual((q / "staged.json.enc").read_text(encoding="utf-8"), "saved results", label)

    def test_each_private_store_uses_its_own_key_in_both_directions(self):
        self.assertEqual({n: k for n, (k, _) in self.steps().items()}, {
            "Restore private held-state": "STATE_KEY", "Restore private staged-review store": "STATE_KEY_2",
            "Protect private held-state (never commit plaintext)": "STATE_KEY", "Protect private staged-review store (never commit plaintext)": "STATE_KEY_2"})

    @unittest.skipUnless(shutil.which("openssl") and shutil.which("bash"), "openssl or bash not available")
    def test_the_owners_tools_open_what_the_workflow_locked(self):
        import staged_review, weekly_digest
        d = Path(tempfile.mkdtemp(prefix="te-owner-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        q = d / "data" / "review-queue"
        q.mkdir(parents=True)
        for name in ("held", "staged"):
            (q / f"{name}.json").write_text(json.dumps({"items": [{"id": name}]}), encoding="utf-8")
        (q / "queue.json").write_text('{"items": [{"id": "x"}]}', encoding="utf-8")
        keys = self.KEYS

        def run(name):
            p = self.run_step(d, name)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for n in self.steps():
            if n.startswith("Protect"):
                run(n)
        self.assertEqual(sorted(p.name for p in q.iterdir()), ["held.json.enc", "queue.json", "staged.json.enc"])
        with mock.patch.dict(os.environ, {"STATE_KEY_2": keys["STATE_KEY_2"]}):
            os.environ.pop("STATE_KEY", None)
            status, staged, held, ledger = weekly_digest.load_inputs(d)
            self.assertEqual((staged["items"], held), ([{"id": "staged"}], {"items": [], "notOpened": True}))
            self.assertIn("were not opened here", str(weekly_digest.build_digest({}, {"items": []}, held, {"runs": []})["problems"]))
            self.assertEqual(staged_review.load_staged(d, "STATE_KEY_2")["items"], [{"id": "staged"}])
        with mock.patch.dict(os.environ, {"STATE_KEY": keys["STATE_KEY"]}):      # the older key must not open the AI results
            with self.assertRaises(RuntimeError):
                staged_review.load_staged(d, "STATE_KEY")
        for n in self.steps():
            if n.startswith("Restore"):
                run(n)
        self.assertEqual([json.loads((q / f"{n}.json").read_text(encoding="utf-8")) for n in ("held", "staged")], [{"items": [{"id": n}]} for n in ("held", "staged")])


class OddAnswers(unittest.TestCase):
    """One odd AI answer holds its own record. It never becomes public, and it never loses the other answers the run has paid for."""

    def go(self, evaluations, **kw):
        q = [pubmed_item(920000 + i, f"A routine tinnitus trial {i}") for i in range(3)]
        return run_scenario({"queue": q, "evaluations": {f"pubmed-{920000 + k}": v for k, v in evaluations.items()}, "settings": {"enabled": True, "mode": "staged", "limitPerRun": 10}, "runs": [{}, {}], **kw})["runs"]

    def test_an_answer_that_names_a_hold_stays_private_and_cannot_be_approved(self):
        import topic_holds
        holds = json.loads((ENGINE / "topic_holds.json").read_text(encoding="utf-8"))["holds"]
        for field in ("summaryForAdmin", "weeklyTitle"):
            runs = self.go({1: {field: "SECRETMARK compared with Lenire"}}, topicHolds=holds)
            for r in runs:
                self.assertEqual((r["leaks"], [i for i in r["queue"] if i.startswith("pubmed-92")]), ([], []))
            self.assertEqual(set(runs[0]["staged"]), {"pubmed-920000", "pubmed-920001", "pubmed-920002"})
        runs = self.go({1: {"summaryForAdmin": "compared with Lenire"}}, topicHolds=holds)
        self.assertEqual(runs[0]["staged"]["pubmed-920001"]["route"], "hold")
        self.assertIn("kept privately", runs[0]["staged"]["pubmed-920001"]["reason"])
        self.assertEqual(runs[1]["totalApiCalls"], 0)                                      # and it is not read and paid for again
        runs = self.go({1: {"summaryForAdmin": "compared with Lenire"}}, topicHolds=holds, runs=[{}, {"decisions": {"decisions": [{"id": "pubmed-920001", "decision": "approve", "evalHash": "@HASH:pubmed-920001"}]}}])
        self.assertIn("pubmed-920001", runs[1]["staged"])
        self.assertEqual(runs[1]["status"]["staged"]["decisions"]["blocked"], 1)

    def test_odd_values_hold_one_record_only(self):
        for odd in ({"proposedScoreChange": "raise it"}, {"proposedRankChange": ["x"]}, {"affectedTreatment": ["cbt"]}, {"mainLimitations": [{"a": 1}]}, {"studyType": {}}, {"whatIsNew": None, "numericalResult": 4}, {"whatIsNew": 7}, {"relevanceCategory": [1]}):
            r = self.go({1: odd})[0]
            self.assertEqual((r["exitCode"], r["leaks"], r["totalApiCalls"]), (0, [], 3), odd)
            self.assertEqual(set(r["staged"]), {"pubmed-920000", "pubmed-920001", "pubmed-920002"}, odd)
            self.assertEqual(r["staged"]["pubmed-920001"]["route"], "hold", odd)
            self.assertNotEqual(r["staged"]["pubmed-920000"]["route"], "hold", odd)

    def test_a_check_that_crashes_holds_one_record_only(self):
        for where, words in (("route", "could not finish"), ("text", "could not be made")):
            r = self.go({}, breakRoute={"pubmed-920001": where})[0]
            self.assertEqual((r["exitCode"], set(r["staged"])), (0, {"pubmed-920000", "pubmed-920001", "pubmed-920002"}), where)
            self.assertEqual(r["staged"]["pubmed-920001"]["route"], "hold")
            self.assertIn(words, r["staged"]["pubmed-920001"]["reason"])

    def test_the_word_none_is_no_proposal(self):
        for word in ("none", "None", "null", "n/a", ""):
            r = self.go({1: {"proposedScoreChange": word, "proposedRankChange": word, "mainLimitations": "one limitation"}})[0]
            self.assertEqual(r["staged"]["pubmed-920001"]["route"], r["staged"]["pubmed-920000"]["route"], word)

    def test_an_answer_that_is_not_an_object(self):
        r = self.go({}, rawAnswers={"pubmed-920001": {"text": "[{}]"}, "pubmed-920002": {"text": '"{}"'}})[0]
        self.assertEqual((r["exitCode"], len(r["staged"]), r["leaks"]), (0, 3, []))


class Shipped(unittest.TestCase):
    def test_the_shipped_settings_require_a_reservation(self):
        s = json.loads((ENGINE / "eval_settings.json").read_text(encoding="utf-8"))
        self.assertIs(s["budget"]["requireReservation"], True)
        self.assertEqual(s["budget"]["monthlyUSD"], 20)


if __name__ == "__main__":
    unittest.main()
