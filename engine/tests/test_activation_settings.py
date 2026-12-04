"""The shipped Phase 1 switches (engine/automation_settings.json), as activated on the owner's approval: exact values, and the paused-record allow-list names only paused guideline records."""
import json, sys, unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))
import listings  # noqa: E402


class Shipped(unittest.TestCase):
    def test_the_shipped_switches(self):
        cfg = json.loads((ENGINE / "automation_settings.json").read_text(encoding="utf-8"))
        s = listings.load_settings(cfg)
        self.assertEqual((s["listings"], s["updateHistory"]), (True, True))
        self.assertEqual(s["includePaused"], ["pubmed-42861423", "pubmed-42861475", "pubmed-42861486"])

    def test_only_paused_pubmed_records_are_on_the_allow_list_and_the_pause_is_untouched(self):
        paused = json.loads((ENGINE / "paused_ids.json").read_text(encoding="utf-8"))["ids"]
        allow = listings.load_settings(json.loads((ENGINE / "automation_settings.json").read_text(encoding="utf-8")))["includePaused"]
        self.assertTrue(set(allow) <= set(paused))
        self.assertEqual(sorted(i for i in paused if i.startswith("pubmed-")), allow)       # the pause list itself is unchanged: still all three, still paused

    def test_the_ai_evaluation_is_on_exactly_as_the_owner_approved(self):
        """On only with these values: private results, most important first, nothing screened out, at most 75 records, $10 a run and $20 a month, money set aside first. Nothing published by it."""
        ev = json.loads((ENGINE / "eval_settings.json").read_text(encoding="utf-8"))
        ev.pop("comment")
        self.assertEqual(ev, {"enabled": True, "mode": "staged", "limitPerRun": 75, "promptCaching": False, "useBatch": False,
                              "sourceVerifiedRelease": False, "sourceVerifiedReleaseMaxPerRun": 3,
                              "triage": {"order": True, "catalogue": False, "shadow": False, "auditSample": 2},
                              "budget": {"monthlyUSD": 20, "perRunUSD": 10, "requireReservation": True}, "enabledSince": "2026-12-15"})


if __name__ == "__main__":
    unittest.main()
