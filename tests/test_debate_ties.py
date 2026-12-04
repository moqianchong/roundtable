"""平票核心只使用冻结的原稿、假选票和核验回执，不启动模型。"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from debate_ties import DIMENSIONS, UNCHECKED, UNKNOWN, evaluate, freeze, parse_receipt, review_topics


class TestDebateTies(unittest.TestCase):
    def setUp(self):
        self.seats = ["a", "b", "c", "d"]
        self.frozen = freeze("session-1", "T2-R4", {"A": "停机一次\n恢复", "B": "长期维护\n不停机"}, {"A": 2, "B": 2})
        self.user_texts = ["生产环境必须不停机"]
        self.same = {"groups": [["A", "B"]], "differences": [], "gaps": [], "criterion": None}
        self.split = {"groups": [["A"], ["B"]], "differences": [
            {"dimension": DIMENSIONS[2], "quotes": {"A": "停机一次", "B": "不停机"}}],
            "gaps": [], "criterion": None}
        self.source = {"field": "是否停机", "source": "A、B 原文", "finding": "A 会停机"}

    def parsed(self, raw, review=False):
        return parse_receipt(json.dumps(raw, ensure_ascii=False), self.frozen, self.user_texts, review)

    def run_case(self, raw, review=None, invalid=None, used=False):
        first = {s: self.parsed(r) for s, r in zip(self.seats, raw) if r is not None}
        rest = None if review is None else {s: self.parsed(r, True) for s, r in zip(self.seats, review) if r is not None}
        return evaluate(self.frozen, self.seats, first, invalid or {}, rest, used)

    def reviewed(self, raw, stance="确认核验", conflicts=(), checks=None):
        return dict(raw, stance=stance, checks=[self.source] if checks is None else checks, conflicts=list(conflicts))

    def test_seed_reproducible_from_all_input_bytes_not_order_or_votes(self):
        sha = lambda v: hashlib.sha256(v.encode()).hexdigest()
        hashes = sorted(sha(v) for v in self.frozen["drafts"].values())
        seed = sha("|".join(["session-1", "T2-R4", *hashes]))
        other = freeze("session-1", "T2-R4", {"B": "长期维护\n不停机", "A": "停机一次\n恢复"}, {"B": 0, "A": 0})
        self.assertEqual(seed, other["seed"])
        self.assertEqual(self.frozen["scores"], other["scores"])
        expected = min(other["drafts"], key=lambda r: sha(seed + ":" + other["hashes"][r]))
        result = self.run_case([self.same] * 4)
        self.assertEqual((result["action"], result["selected"]), ("selected", expected))
        change = freeze("session-1", "T2-R4", {"B": "长期维护\r\n不停机", "A": "停机一次\n恢复"}, {"A": 0, "B": 0})
        self.assertNotEqual(change["hashes"]["B"], other["hashes"]["B"])

    def test_identical_bytes_pick_minimum_reference_and_ignore_attempted_split(self):
        self.frozen = freeze("j", 3, {"B": "相同\n原稿", "A": "相同\n原稿"}, {"B": 0, "A": 0})
        result = self.run_case([self.same] * 4)
        self.assertEqual(result["selected"], "A")
        forged = dict(self.split, differences=[{"dimension": DIMENSIONS[0], "quotes": {"A": "相同", "B": "原稿"}}])
        with self.assertRaises(ValueError):
            self.parsed(forged)

    def test_validation_prevents_incomplete_partitions_fabricated_sources_criteria_and_axes(self):
        for raw in (
            dict(self.same, groups=[["A"], ["A"]]), dict(self.same, groups=[["A"]]),
            dict(self.split, differences=[]), dict(self.split, criterion={"quote": "费用最低", "group": ["A"]}),
            dict(self.split, criterion={"quote": self.user_texts[0], "group": ["A", "B"]}),
            dict(self.split, differences=[{"dimension": "措辞", "quotes": {"A": "停机", "B": "维护"}}]),
            dict(self.split, differences=[{"dimension": DIMENSIONS[2], "quotes": {"A": "停机半天", "B": "维护"}}]),
            dict(self.split, differences=[{"dimension": DIMENSIONS[2], "quotes": {"A": UNKNOWN, "B": UNKNOWN}}]),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.parsed(raw)
        with self.assertRaises(ValueError):
            parse_receipt('{"groups":0,"groups":[]}', self.frozen, [])

    def test_known_tradeoff_and_preexisting_unanimous_criterion(self):
        undecided = self.run_case([self.split] * 4)
        self.assertEqual((undecided["reason_code"], undecided["action"]), ("tradeoff", "user"))
        self.assertEqual(len(undecided["comparison"][DIMENSIONS[2]]["B"]), 4)
        c = {"quote": self.user_texts[0], "group": ["B"]}
        accepted = self.run_case([dict(self.split, criterion=c)] * 4)
        self.assertEqual((accepted["reason_code"], accepted["selected"], accepted["criterion"]),
                         ("criterion", "B", c["quote"]))

    def test_partly_reported_criterion_requires_active_confirmation(self):
        c = {"quote": self.user_texts[0], "group": ["B"]}
        with_c = dict(self.split, criterion=c)
        raw = [with_c, self.split, self.split, self.split]
        self.assertEqual(self.run_case(raw)["action"], "review")
        confirmed = self.run_case(raw, [self.reviewed(with_c)] * 4)
        disputed = self.run_case(raw, [self.reviewed(r) for r in raw])
        self.assertEqual(confirmed["selected"], "B")
        self.assertEqual(disputed["action"], "user")
        self.assertIn(c, disputed["criteria"])

    def test_missing_returns_unconfirmed_and_preserves_all_choices(self):
        r = self.run_case([self.same, self.same, self.same, None])
        self.assertEqual((r["missing"], r["reason_code"], r["representatives"]), (["d"], "unconfirmed", ["A", "B"]))
        a = self.run_case([self.same] * 3 + [self.split], [self.reviewed(self.same)] * 3 + [None])
        self.assertEqual((a["action"], a["reason_code"]), ("user", "fact_conflict"))
        self.assertIn("拆组方逾期", a["reason"])

    def test_withdrawn_split_does_not_block_equivalent(self):
        raw = [self.same] * 3 + [self.split]
        review = [self.reviewed(self.same)] * 3 + [self.reviewed(self.same, "撤回误读拆组")]
        self.assertEqual(self.run_case(raw)["action"], "review")
        r = self.run_case(raw, review)
        self.assertEqual(r["reason_code"], "equivalent")
        self.assertTrue(any("撤回" in n for n in r["notes"]))
        no_source = [self.reviewed(self.same, checks=[])] + review[1:]
        self.assertEqual(self.run_case(raw, no_source)["reason_code"], "fact_conflict")

    def test_conflicting_partitions_without_active_fact_dispute_refine_into_groups(self):
        raw = [self.same] * 3 + [self.split]
        review = [self.reviewed(self.same)] * 3 + [self.reviewed(self.split, "维持拆组")]
        r = self.run_case(raw, review)
        self.assertEqual((r["action"], r["reason_code"], r["groups"]), ("user", "tradeoff", [["A"], ["B"]]))

    def test_material_fact_conflict_is_bounded_even_if_all_now_propose_same_partition(self):
        raw = [self.same] * 3 + [self.split]
        con_a = dict(self.source, refs=["A", "B"], finding="A 需要一次整机停机")
        con_b = dict(self.source, refs=["A", "B"], finding="A 仅停一个节点，整机不停机")
        for now in (self.same, self.split):
            with self.subTest(now=now):
                review = [self.reviewed(now, conflicts=[con_a])] * 3 + [self.reviewed(self.split, "维持拆组", [con_b])]
                r = self.run_case(raw, review)
                self.assertEqual((r["action"], r["disputed_refs"]), ("clarify", ["A", "B"]))
                self.assertIn("整机", r["conflicts"]["d"][0]["finding"])
                self.assertEqual(self.run_case(raw, review, used=True)["action"], "user")
                review[-1] = self.reviewed(self.split, "维持拆组")
                self.assertEqual(self.run_case(raw, review)["reason_code"], "fact_conflict")
                self.assertEqual(self.run_case(raw, review)["action"], "user")

    def test_unchecked_material_fact_prevents_automatic_equivalence(self):
        raw = [dict(self.same, gaps=["是否停机"])] + [self.same] * 3
        self.assertEqual(self.run_case(raw)["action"], "review")
        for checks in ([], [dict(self.source, finding=UNCHECKED)]):
            r = self.run_case(raw, [self.reviewed(self.same, checks=checks)] * 4)
            self.assertEqual((r["action"], r["reason_code"]), ("user", "fact_conflict"))
        r = self.run_case(raw, [self.reviewed(self.same)] * 4)
        self.assertEqual(r["reason_code"], "equivalent")

    def test_unsubstantiated_split_not_counted_others_can_supply_quotes(self):
        raw = [self.same] * 3 + [None]
        bad = {"d": "拆组：我猜 A 一定更贵"}
        self.assertEqual(self.run_case(raw, invalid=bad)["action"], "review")
        review = [self.reviewed(self.same)] * 3 + [self.reviewed(self.split)]
        r = self.run_case(raw, review, invalid=bad)
        self.assertEqual((r["action"], r["reason_code"]), ("selected", "equivalent"))
        self.assertTrue(any("未采信" in note for note in r["notes"]))
        review[1] = self.reviewed(self.split)
        s = self.run_case(raw, review, invalid=bad)
        self.assertEqual((s["action"], s["reason_code"]), ("user", "tradeoff"))
        self.assertTrue(any("引文支持" in note for note in s["notes"]))

    def test_common_refinement_for_crossing_partitions(self):
        self.frozen = freeze("session", 1, {r: r for r in "ABCD"}, {r: 1 for r in "ABCD"})
        partitions = [[["A", "B"], ["C", "D"]], [["A", "C"], ["B", "D"]]]
        raw = [dict(self.split, groups=g, differences=[{"dimension": DIMENSIONS[0], "quotes": self.frozen["drafts"]}])
               for g in partitions] * 2
        r = self.run_case(raw, [self.reviewed(x, "维持拆组") for x in raw])
        self.assertEqual((r["action"], r["groups"]), ("user", [[c] for c in "ABCD"]))

    def test_partial_corroboration_of_invalid_claims_cannot_silently_merge_different_drafts(self):
        self.frozen = freeze("s", 1, {r: r for r in "ABC"}, {r: 0 for r in "ABC"})
        equivalent = dict(self.same, groups=[list("ABC")])
        splits = [dict(self.split, groups=g, differences=[{"dimension": DIMENSIONS[0], "quotes": self.frozen["drafts"]}])
                  for g in ([["A", "B"], ["C"]], [["A"], ["B", "C"]])]
        raw = [equivalent, equivalent, None, None]
        review = [self.reviewed(x) for x in [equivalent, equivalent, *splits]]
        # 两份补提拆组均有未获支持的部分，但双方都举证 A 与 C 有别。
        r = self.run_case(raw, review, invalid={"c": "缺少引文", "d": "缺少引文"})
        self.assertEqual((r["action"], r["reason_code"]), ("user", "fact_conflict"))
        self.assertCountEqual(r["representatives"], list("ABC"))


    def test_different_excerpt_lengths_preserve_user_criterion_without_merging_negation(self):
        self.user_texts = ["本次优先避免停机。"]
        def row(quote):
            return dict(self.split, criterion={"quote": quote, "group": ["B"]})
        rows = [row("本次优先避免停机")] * 2 + [row("优先避免停机")] * 2
        result = self.run_case(rows)
        self.assertEqual((result["action"], result["selected"], result["criterion"]),
                         ("selected", "B", "本次优先避免停机"))
        self.user_texts = ["本次不优先避免停机。"]
        rows[:2] = [row("本次不优先避免停机")] * 2
        self.assertEqual(self.run_case(rows, [self.reviewed(r) for r in rows])["action"], "user")
        truncated = [row("优先避免停机")] * 4
        self.assertEqual(self.run_case(truncated, [self.reviewed(r) for r in truncated])["action"], "user")
        self.user_texts = ["本次优先避免停机。", "本次不优先避免停机。"]
        self.assertEqual(self.run_case(truncated, [self.reviewed(r) for r in truncated])["action"], "user")

    def test_opposed_reports_about_service_interruption_refer_to_the_same_fact(self):
        raw = [self.same] * 3 + [self.split]
        conflicts = [dict(self.source, field="是否需要停机", refs=["A", "B"], finding="需要停机"),
                     dict(self.source, field="是否中断服务", refs=["A", "B"], finding="无需停机")]
        reviews = [self.reviewed(self.same, conflicts=conflicts[:1])] * 3 + [
            self.reviewed(self.split, "维持拆组", conflicts=conflicts[1:])]
        self.assertEqual(self.run_case(raw, reviews)["action"], "clarify")
        self.assertEqual(self.run_case(raw, reviews, used=True)["action"], "user")
        conflicts[1]["field"] = "停机时长"
        self.assertEqual(self.run_case(raw, reviews)["action"], "user")

    def test_shared_user_source_requires_same_full_statement_and_group(self):
        self.user_texts = ["常规发布优先上线速度，紧急修复优先回滚。", "本次不优先避免停机。"]
        def row(ref, group="B", **kwargs):
            return dict(self.split, criterion={"id": ref, "group": [group], **kwargs})
        result = self.run_case([row("U1.1")] * 4)
        self.assertEqual(result["criterion"], self.user_texts[0][:-1])
        for other in (row("U2.1"), row("U1.1", group="A"), self.split):
            rows = [row("U1.1")] * 3 + [other]
            self.assertEqual(self.run_case(rows, [self.reviewed(r) for r in rows])["action"], "user")
        for bad in (row("U3.1"), row("U2.1", quote="优先避免停机")):
            with self.assertRaises(ValueError):
                self.parsed(bad)

    def test_review_anchors_share_an_issue_and_require_opposite_positions(self):
        diff = dict(self.split["differences"][0], question="B 是否承诺在发布期间保留服务？")
        split = dict(self.split, differences=[diff])
        rows = [self.same] * 3 + [split]
        initial = {s: self.parsed(r) for s, r in zip(self.seats, rows)}
        topics = review_topics(self.frozen, initial)
        self.assertEqual(topics["F1"]["field"], diff["question"])
        confirmed = {}
        for seat, row in zip(self.seats, rows):
            split_vote = seat == "d"
            conflict = dict(self.source, refs=["A", "B"], issue_id="F1", position="否定" if split_vote else "肯定",
                            field="在线承诺" if split_vote else "服务持续性", finding="无不停服承诺" if split_vote else "承诺不停服")
            raw = self.reviewed(row, "维持拆组" if split_vote else "确认核验", [conflict])
            confirmed[seat] = parse_receipt(json.dumps(raw), self.frozen, self.user_texts, True, topics)
        self.assertEqual(evaluate(self.frozen, self.seats, initial, {}, confirmed)["action"], "clarify")
        confirmed["d"]["conflicts"][0]["position"] = "肯定"
        self.assertEqual(evaluate(self.frozen, self.seats, initial, {}, confirmed)["action"], "user")
        raw["conflicts"][0]["issue_id"] = "F404"
        with self.assertRaises(ValueError):
            parse_receipt(json.dumps(raw), self.frozen, self.user_texts, True, topics)

    def test_checked_gap_can_use_its_shared_id_with_a_different_field_label(self):
        rows = [dict(self.same, gaps=["归档验收由谁负责"])] + [self.same] * 3
        initial = {s: self.parsed(row) for s, row in zip(self.seats, rows)}
        topics = review_topics(self.frozen, initial)
        record = self.reviewed(self.same, checks=[{"field": "签收人", "issue_id": "F1",
                                                   "source": "任务清单第 2 行", "finding": "当班负责人"}])
        response = parse_receipt(json.dumps(record), self.frozen, self.user_texts, True, topics)
        result = evaluate(self.frozen, self.seats, initial, {}, dict.fromkeys(self.seats, response))
        self.assertEqual(result["reason_code"], "equivalent")


if __name__ == "__main__":
    unittest.main(verbosity=2)

