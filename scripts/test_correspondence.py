import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from candidate_extractor import build, url_id
from correspondence import build_correspondence


def email(uid, *, folder="INBOX", listing=None, **fields):
    record = {"folder": folder, "uidvalidity": "1", "uid": uid, **fields}
    if listing is not None:
        record.update(subject=f"(Objekt {listing})", **{"from": [{"email": "agent@immobilienscout24.de"}]})
    return record


def key(uid, folder="INBOX"):
    return [folder, 1, uid]


def reconcile(records):
    candidates, reviews, _, _, _ = build(records)
    return build_correspondence(records, candidates, reviews, listing_id_for_url=url_id)


class CorrespondenceTests(unittest.TestCase):
    def test_links_direct_and_transitive_replies_using_both_headers(self):
        anchor = email(1, listing=123456789, message_id="<Root@EXAMPLE.test>")
        reply = email(2, folder="Sent", message_id="<reply@example.test>",
                      in_reply_to="(thread) <Root@example.TEST>")
        followup = email(3, message_id="<response@example.test>", in_reply_to="<reply@example.test>",
                         references="<Root@example.test>\r\n\t<reply@example.test> <reply@example.test>")
        second_anchor = email(4, listing=123456789, in_reply_to="<Root@example.test>")
        other = email(5, listing=987654321)
        rows = [anchor, reply, followup, second_anchor, other]
        report, counts = reconcile(rows)

        self.assertEqual((report, counts), reconcile(rows[::-1]))
        self.assertEqual(counts, {"threads": 1, "newly_linked_emails": 2, "review_threads": 0,
                                  "emails_with_missing_parent_refs": 0})
        thread, = report["threads"]
        self.assertEqual(thread["email_keys"], [key(1), key(3), key(4), key(2, "Sent")])
        self.assertEqual(thread["anchor_email_keys"], [key(1), key(4)])
        self.assertEqual(thread["status"], "linked")
        candidate_id, = thread["candidate_ids"]
        self.assertEqual([link["email_key"] for link in report["links"]], [key(3), key(2, "Sent")])
        self.assertTrue(all(link["candidate_id"] == candidate_id and link["thread_id"] == thread["thread_id"]
                            for link in report["links"]))
        self.assertEqual(thread["header_evidence"], [
            {"from_email_key": key(3), "to_email_key": key(1), "header": "References"},
            {"from_email_key": key(3), "to_email_key": key(2, "Sent"), "header": "In-Reply-To"},
            {"from_email_key": key(3), "to_email_key": key(2, "Sent"), "header": "References"},
            {"from_email_key": key(4), "to_email_key": key(1), "header": "In-Reply-To"},
            {"from_email_key": key(2, "Sent"), "to_email_key": key(1), "header": "In-Reply-To"},
        ])
        self.assertNotIn("example.test", json.dumps(report).lower())

    def test_property_evidence_blocks_links_across_a_component(self):
        anchor = email(1, listing=123456789, message_id="<root@example.test>")
        reply = email(2, in_reply_to="<root@example.test>")
        cases = [
            (email(3, listing=987654321), "multiple_candidates"),
            (email(3, subject="Re: Musterstraße 27"), "multiple_candidates"),
            (email(3, listing=123456789, urls=["https://www.immobilienscout24.de/expose/987654321"]),
             "review_conflicting_ids"),
            (email(3, **{"from": [{"email": "angebot@suchen.immowelt.de"}]}, subject="2 neue Angebote",
                   body="690.000 €\nBalkonwohnung\n3 Zimmer . 86 m²\nMünchen (80999)\nMehr Informationen"),
             "review_partial_alert"),
        ]
        for affected, reason in cases:
            with self.subTest(reason=reason):
                affected["references"] = "<root@example.test>"
                report, counts = reconcile([anchor, reply, affected])
                self.assertEqual(report["links"], [])
                self.assertEqual(counts["review_threads"], 1)
                self.assertIn(reason, report["threads"][0]["review_reasons"])

    def test_no_candidate_or_only_unresolved_candidate_holds_for_review(self):
        for subject, reason in (("Hello", "no_candidate"), ("Re: Musterstraße 27", "unresolved_candidate")):
            with self.subTest(reason=reason):
                report, _ = reconcile([email(1, message_id="<root@example.test>", subject=subject),
                                       email(2, in_reply_to="<root@example.test>")])
                self.assertEqual(report["links"], [])
                self.assertEqual(report["threads"][0]["review_reasons"], [reason])

    def test_already_observed_members_and_absent_review(self):
        rows = [email(1, listing=123456789, message_id="<root@example.test>"),
                email(2, listing=123456789, in_reply_to="<root@example.test>")]
        report, _ = reconcile(rows)
        self.assertEqual(report["threads"][0]["status"], "anchored")
        self.assertEqual(report["links"], [])
        candidates, reviews, _, _, _ = build(rows)
        report, _ = build_correspondence(
            [*rows, email(3, in_reply_to="<root@example.test>")], candidates, reviews, listing_id_for_url=url_id,
        )
        self.assertEqual([link["email_key"] for link in report["links"]], [key(3)])

    def test_duplicate_owners_and_references_block_links_without_joining(self):
        rows = [
            email(1, listing=123456789, message_id="<root@example.test>"),
            email(2, message_id="<dupe@EXAMPLE.test>", in_reply_to="<root@example.test>"),
            email(3, message_id="<dupe@example.test>", subject="Newsletter"),
            email(4, in_reply_to="<dupe@example.test>"),
            email(5, in_reply_to="<root@example.test>"),
            email(6, listing=987654321, message_id="<other@example.test>"),
            email(7, in_reply_to="<other@example.test>", references="<dupe@example.test>"),
        ]
        report, counts = reconcile(rows)
        self.assertEqual(report["links"], [])
        self.assertEqual(counts, {"threads": 3, "newly_linked_emails": 0, "review_threads": 3,
                                  "emails_with_missing_parent_refs": 0})
        self.assertEqual([thread["email_keys"] for thread in report["threads"]],
                         [[key(1), key(2), key(5)], [key(4)], [key(6), key(7)]])
        self.assertTrue(all("ambiguous_message_id" in thread["review_reasons"] for thread in report["threads"]))
        self.assertEqual(report["threads"][1]["header_evidence"], [])

    def test_missing_and_excluded_targets_do_not_create_edges(self):
        rows = [
            email(1, listing=123456789, message_id="<root@example.test>"),
            email(2, subject="Newsletter", message_id="<newsletter@example.test>",
                  in_reply_to="<root@example.test>", references="<missing@example.test>"),
            email(3, in_reply_to="<newsletter@example.test>"),
            email(4, in_reply_to="<missing@example.test>", references="<missing@example.test>"),
            email(5, references="<missing@example.test>"),
            email(6, in_reply_to="<root@example.test>", references="<another-missing@example.test>"),
        ]
        report, counts = reconcile(rows)
        self.assertEqual([thread["email_keys"] for thread in report["threads"]], [[key(1), key(6)]])
        self.assertEqual(report["missing_parent_email_keys"], [key(4), key(5), key(6)])
        self.assertEqual(counts["emails_with_missing_parent_refs"], 3)
        self.assertEqual(counts["review_threads"], 1)
        self.assertEqual(report["threads"][0]["review_reasons"], ["missing_archived_parent"])
        self.assertEqual(report["links"], [])

    def test_legacy_fields_malformed_ids_self_reference_and_local_part_case(self):
        rows = [
            email(1, listing=123456789, message_id="<Root@example.test>", in_reply_to="<Root@example.test>"),
            email(2, message_id={"invalid": True}, in_reply_to=None, references=["<Root@example.test>"]),
            email(3, in_reply_to="Root@example.test",
                  references='(<Root@example.test> (ignored)) "<Root@example.test>" <<Root@example.test>>'),
            email(4, references="<root@example.test> <broken> <Root@.example.test> <bad..dot@example.test>"),
            email(5),
            email(6, message_id="<one@example.test> <two@example.test>"),
            email(7, references="<two@example.test>"),
        ]
        report, counts = reconcile(rows)
        self.assertEqual(report["threads"], [])
        self.assertEqual(report["links"], [])
        self.assertEqual(report["missing_parent_email_keys"], [key(4), key(7)])
        self.assertEqual(counts["emails_with_missing_parent_refs"], 2)

    def test_owner_header_requires_a_single_id_with_balanced_comments(self):
        for malformed in ("junk <Root@example.test>", "<Root@example.test> (unterminated",
                          "junk <Root@example.test> (unterminated", "<Root@example.test>\n"):
            with self.subTest(malformed=malformed):
                report, counts = reconcile([email(1, listing=123456789, message_id=malformed),
                                            email(2, in_reply_to="<Root@example.test>")])
                self.assertEqual(report["threads"], [])
                self.assertEqual(report["links"], [])
                self.assertEqual(counts["emails_with_missing_parent_refs"], 1)
        valid = "(comment (nested <ignore@example.test>))\r\n\t<Root@EXAMPLE.test> (closing \\) comment)"
        report, counts = reconcile([email(1, listing=123456789, message_id=valid),
                                    email(2, in_reply_to="<Root@example.test>")])
        self.assertEqual(counts["emails_with_missing_parent_refs"], 0)
        self.assertEqual([link["email_key"] for link in report["links"]], [key(2)])

    def test_malformed_owner_claim_makes_a_valid_owner_ambiguous(self):
        for malformed in ("<Root@example.test> <Another@example.test>",
                          "junk <Root@example.test> (unterminated"):
            with self.subTest(malformed=malformed):
                rows = [
                    email(1, listing=123456789, message_id="<Root@EXAMPLE.test>",
                          in_reply_to="<sent@example.test>"),
                    email(2, message_id=malformed),
                    email(3, message_id="<sent@example.test>"),
                    email(4, in_reply_to="<Root@example.test>"),
                ]
                report, counts = reconcile(rows)
                self.assertEqual(report["links"], [])
                self.assertEqual(counts["review_threads"], 2)
                self.assertEqual(counts["emails_with_missing_parent_refs"], 0)
                self.assertEqual([thread["email_keys"] for thread in report["threads"]],
                                 [[key(1), key(3)], [key(4)]])
                self.assertTrue(all("ambiguous_message_id" in thread["review_reasons"]
                                    for thread in report["threads"]))
                self.assertEqual(report["threads"][1]["header_evidence"], [])

    def test_unobserved_reply_with_same_namespace_url_conflict_holds_thread(self):
        anchor = email(1, listing=123456789, message_id="<anchor@example.test>")
        sent = email(2, folder="Sent", in_reply_to="<anchor@example.test>",
                     **{"from": [{"email": "sender@example.test"}]})
        matching = "https://www.immobilienscout24.de/expose/123456789"
        mismatched = "https://www.immobilienscout24.de/expose/987654321"
        unrelated_namespace = "https://www.immowelt.de/expose/expose-abc"
        for urls in ([matching], [unrelated_namespace], [matching, unrelated_namespace]):
            with self.subTest(urls=urls):
                report, _ = reconcile([anchor, dict(sent, urls=urls)])
                self.assertEqual([link["email_key"] for link in report["links"]], [key(2, "Sent")])

        rows = [anchor, dict(sent, urls=[matching, mismatched])]
        candidates, reviews, _, _, _ = build(rows)
        report, counts = reconcile(rows)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(reviews[0]["reason"], "review_unrecognized")
        self.assertEqual(report["links"], [])
        self.assertEqual(counts["review_threads"], 1)
        thread, = report["threads"]
        self.assertEqual(thread["review_reasons"], ["conflicting_listing_url"])
        self.assertEqual(thread["anchor_email_keys"], [key(1)])

    def test_incomplete_scanner_body_holds_an_otherwise_linkable_reply(self):
        anchor = email(1, listing=123456789, message_id="<anchor@example.test>", body_status="complete")
        reply = email(2, in_reply_to="<anchor@example.test>")
        for complete in (reply, dict(reply, body_status="complete", body="Thank you.")):
            report, _ = reconcile([anchor, complete])
            self.assertEqual([link["email_key"] for link in report["links"]], [key(2)])
        for body_status in ("headers_only", "skipped_size_limit", "skipped_unknown_size", "truncated",
                            "error", "unknown"):
            with self.subTest(body_status=body_status):
                report, counts = reconcile([anchor, dict(reply, body_status=body_status, body=None)])
                self.assertEqual(report["links"], [])
                self.assertEqual(counts["review_threads"], 1)
                self.assertEqual(report["threads"][0]["review_reasons"], ["incomplete_message_body"])

    def test_self_reference_and_directed_cycles_hold_connected_threads(self):
        for parent in ("<anchor@example.test>", "<reply@example.test>"):
            with self.subTest(parent=parent):
                rows = [
                    email(1, listing=123456789, message_id="<anchor@example.test>", references=parent),
                    email(2, message_id="<reply@example.test>", in_reply_to="<anchor@example.test>"),
                ]
                report, counts = reconcile(rows)
                self.assertEqual(report["links"], [])
                self.assertEqual(counts["review_threads"], 1)
                thread, = report["threads"]
                self.assertEqual(thread["review_reasons"], ["inconsistent_thread_headers"])
                self.assertTrue(all(edge["from_email_key"] != edge["to_email_key"]
                                    for edge in thread["header_evidence"]))

    def test_cli_writes_private_report_and_keeps_source_observations(self):
        rows = [email(1, listing=123456789, body="Kaufpreis: 790.000 €", flags=["\\Flagged"],
                      message_id="<root@example.test>"),
                email(2, folder="Sent", in_reply_to="<root@example.test>", flags=["\\Seen"])]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "emails.jsonl"
            input_text = "".join(json.dumps(row) + "\n" for row in rows)
            source.write_text(input_text, encoding="utf-8")
            output = Path(directory) / "runs"
            subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("candidate_extractor.py")),
                            "--input", str(source), "--output-dir", str(output)],
                           capture_output=True, check=True, text=True)
            run, = output.iterdir()
            report_path = run / "correspondence.json"
            expected_report, expected_counts = reconcile(rows)
            self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)
            self.assertEqual(json.loads(report_path.read_text(encoding="utf-8")), expected_report)
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["extractor_version"], "0.3")
            self.assertEqual(summary["correspondence"], expected_counts)
            self.assertEqual(source.read_text(encoding="utf-8"), input_text)
            candidates, reviews, suggestions, conflicts, _ = build(rows)
            for name, result in (("candidates", candidates), ("review_emails", reviews),
                                 ("merge_suggestions", suggestions), ("identity_conflicts", conflicts)):
                self.assertEqual(json.loads((run / f"{name}.json").read_text(encoding="utf-8")), result)
            observation, = candidates[0]["observations"]
            self.assertEqual(observation["price_eur"], 790000)
            self.assertEqual(observation["flags"], ["\\Flagged"])
            self.assertEqual(candidates[0]["email_count"], 1)
            self.assertTrue((run / "candidates.csv").is_file())


if __name__ == "__main__":
    unittest.main()
