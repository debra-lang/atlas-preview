"""A trial record's results may be cut to fit, but a cut is never silent (science check, 4 December 2026).
The case: NCT04826237, a terminated trial, 3 participants. Its results tables have more than 4 rows (one per ear). The old builder kept the first 4 rows
of every table without saying so, so the record read "critical sections missing: no" while the less favourable values were missing."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import registry_record as rr


def study(rows=6, analyses=4, ae_groups=8, periods=2, denoms=2):
    groups = [{"id": "OG000", "title": "Statin"}, {"id": "OG001", "title": "Placebo"}]
    measure = {"type": "PRIMARY", "title": "Articulation Index", "timeFrame": "2 weeks", "groups": groups,
               "denoms": [{"units": "Participants", "counts": [{"groupId": "OG000", "value": "2"}, {"groupId": "OG001", "value": "1"}]},
                          {"units": "Ears", "counts": [{"groupId": "OG000", "value": "4"}, {"groupId": "OG001", "value": "2"}]},
                          {"units": "Visits", "counts": [{"groupId": "OG000", "value": "8"}]}][:denoms],
               "classes": [{"title": f"Ear {i}", "categories": [{"measurements": [{"groupId": "OG000", "value": str(30 + i)}, {"groupId": "OG001", "value": str(90 + i)}]}]} for i in range(rows)],
               "analyses": [{"statisticalMethod": f"Method {i}", "pValue": "0.5"} for i in range(analyses)]}
    return {"hasResults": True,
            "protocolSection": {"identificationModule": {"nctId": "NCT04826237", "briefTitle": "Statin added to steroids for sudden hearing loss"},
                                "statusModule": {"overallStatus": "TERMINATED"}},
            "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [measure]},
                               "adverseEventsModule": {"eventGroups": [{"id": f"EG{i}", "title": f"Group {i}", "seriousNumAffected": 0, "seriousNumAtRisk": 1} for i in range(ae_groups)]},
                               "participantFlowModule": {"periods": [{"title": f"Period {i}", "milestones": [{"type": "STARTED", "achievements": [{"groupId": "FG000", "numSubjects": "1"}]}]} for i in range(periods)]}}}


class Cuts(unittest.TestCase):
    def test_all_rows_shown_when_they_fit(self):
        text, meta = rr.build_ctgov_record(study())
        for i in range(6):
            self.assertIn(f"OG000: {30 + i}", text.replace("Statin", "OG000"))
        self.assertIn("Ear 5", text)
        self.assertIn("Method 3", text)
        self.assertIn("Group 7", text)
        self.assertIn("Period 1", text)
        self.assertIn("Ears", text)
        self.assertFalse(meta["criticalOmitted"])

    def test_a_cut_table_is_recorded_as_critical(self):
        text, meta = rr.build_ctgov_record(study(rows=30))
        self.assertEqual(meta["completeness"], "TRUNCATED")
        self.assertTrue(meta["criticalOmitted"])
        self.assertIn("CRITICAL SECTIONS MISSING: yes", text)
        self.assertIn("results.values", text)

    def test_cut_adverse_event_groups_and_analyses_are_recorded(self):
        for kw, label in (({"ae_groups": 20}, "results.adverseEventGroups"), ({"analyses": 12}, "results.analyses"), ({"periods": 5}, "results.participantFlow"), ({"denoms": 3}, "results.denominators")):
            text, meta = rr.build_ctgov_record(study(**kw))
            self.assertTrue(meta["criticalOmitted"], label)
            self.assertIn(label, " ".join(o["section"] for o in meta["omitted"]), label)


if __name__ == "__main__":
    unittest.main()
