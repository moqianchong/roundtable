"""对已全票认可、首选并列的原稿做一次有界的核验。此模块不调用模型。"""
from __future__ import annotations

import hashlib
import json
import re
from itertools import combinations


DIMENSIONS = (
    "动作、产出与验收条件（含时限）", "权限与安全边界", "一次性代价与运行中断",
    "持续代价与长期维护", "风险与可逆性",
)
UNKNOWN = "原文未写明"
UNCHECKED = "原文及现有资料未写明"


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def freeze(session_id, round_id, drafts, first_votes):
    """只接受并列最高的全票稿；上游负责从有效选票产生这两个字典。"""
    if len(drafts) < 2 or set(first_votes) != set(drafts):
        raise ValueError("并列稿与票数必须逐项对应")
    votes = list(first_votes.values())
    if any(type(v) is not int or v < 0 for v in votes) or len(set(votes)) != 1:
        raise ValueError("入围稿的首选票必须相同")
    if any(not isinstance(body, str) or not body.strip() for body in drafts.values()):
        raise ValueError("入围稿缺少原文")
    hashes = {ref: _digest(body) for ref, body in drafts.items()}
    # 当前稿号含席位名/作者，不能用来排列不同的稿件。相同原文才按稿号去重。
    seed = _digest("|".join([str(session_id), str(round_id), *sorted(hashes.values())]))
    return {"session_id": str(session_id), "round_id": str(round_id), "drafts": dict(drafts),
            "first_votes": dict(first_votes), "hashes": hashes, "seed": seed,
            "scores": {ref: _digest(f"{seed}:{digest}") for ref, digest in hashes.items()}}


def _user_statements(user_texts):
    """用用户原话的位置作共同依据。保留同一句内的条件、转折和否定。"""
    statements = {}
    for message, text in enumerate(user_texts, 1):
        if not isinstance(text, str):
            continue
        for i, item in enumerate(re.split(r"[。！？\r\n]+", text), 1):
            if item.strip():
                statements[f"U{message}.{i}"] = item.strip()
    return statements


def review_topics(frozen, receipts):
    """把核验阶段已有的缺项、拆组依据编号，供各席在同一轮明确指认争议。"""
    topics = []
    for seat in sorted(receipts):
        record = receipts[seat]
        for a, b in combinations(sorted(frozen["drafts"]), 2):
            items = [{"refs": [a, b], "field": gap} for gap in record["gaps"]]
            if not _together(record, a, b):
                for difference in record["differences"]:
                    quotes = difference["quotes"]
                    if quotes[a] != quotes[b]:
                        items.append({"refs": [a, b], "field": difference.get("question") or
                                      f"{difference['dimension']}上这两段引文所示的差异是否成立",
                                      "quotes": {a: quotes[a], b: quotes[b]}})
            for item in items:
                if item not in topics:
                    topics.append(item)
    return {f"F{i}": item for i, item in enumerate(topics, 1)}


def _same_user_statement(full, quote):
    words = quote.strip().rstrip("。！？")
    return full == words or any(full == prefix + words for prefix in ("本次", "此次", "这次"))


def receipt_prompt(frozen, user_texts, review=False, topics=None):
    refs = "、".join(sorted(frozen["drafts"]))
    axes = "、".join(DIMENSIONS)
    template = {"groups": [["稿号A"], ["稿号B"]],
                "differences": [{"dimension": DIMENSIONS[2], "quotes": {"稿号A": "逐字摘录", "稿号B": UNKNOWN}}],
                "gaps": [], "criterion": None}
    note = ""
    if review:
        template.update(stance="确认核验", checks=[], conflicts=[])
        note = (
            "这是唯一一轮核实。先阅读各席回执和未通过格式校验的原话。有证据可补提合规拆组；"
            "没有佐证的异议不纳入有效拆组。返回核实后完整、真实的分组与证据。"
            "原先拆组且现撤回误读填 stance=撤回误读拆组，仍坚持填 维持拆组，其他填 确认核验。"
            "合并方须引证原文或现有资料回应分组差异，拆组方也须说明依据。"
            'checks 数组每项为 {"field":"待核实字段，沿用首次回执 gaps 原词","source":"实际核对的稿号/任务资料位置",'
            '"finding":"核实结论"}；查不清填“原文及现有资料未写明”。具体事实缺项必须补查一次。'
            "对编号列出的缺项，也可在 checks 中填 issue_id，用自己的文字记录该字段。"
            "有其他席引用过用户准则时，明确确认其原话、适用性及唯一指向后填入 criterion；"
            "如有歧义，在 checks 列出原话与原因并令 criterion=null。"
            '仅对仍主动维持的、影响分组的关键事实冲突，双方均另填 conflicts 数组，'
            '每项 {"refs":["冲突稿号A","冲突稿号B"],"field":"争议事实字段","source":"本席引证出处","finding":"本席事实结论"}。'
            '同一事实请引用下列共同的 issue_id，并以 position="肯定" 或 "否定" 明确回答该编号的问题。'
            "仅在稿号、事实和问题均相符时使用编号，保留自己对字段的称呼、来源和实际判断。"
            "不同事实不能共用一个编号。"
            "已确认事实、只剩代价偏好时 conflicts=[]。"
        ) + "\n本轮事实问题：" + json.dumps(topics or {}, ensure_ascii=False) + "\n"
    return (
        f"只核验这批冻结稿（{refs}），不重投。按这五项核对等价性：{axes}。"
        "纯措辞、风格、排版差异不拆组。只交一个 JSON 对象，勿写解释。"
        f"结构示例 {json.dumps(template, ensure_ascii=False)}。"
        "groups 为完整分区，每一实际稿号出现一次。differences 可按维度列多项，仅用上述维度名；"
        "每项 quotes 用全部实际稿号作键，各值为该稿的逐字原文片段，未写的事项填“原文未写明”；"
        "对影响分组、可能有不同解释的关键事实，在同一项的 question 写明可用是/否回答的具体问题。"
        "拆组须以至少一个维度的相异事实区分各组。gaps 列出能在已有资料中核查且影响分组的具体缺项，没有填 []。"
        'criterion 只可引用用户此前明示且唯一指向某个完整组的准则。确认整条原话（含全部前提和否定）适用时，'
        '填 {"id":"原话编号","group":["实际稿号"]}，也可用 quote 提供逐字的完整准则。没有或有歧义填 null。'
        + note + "\n可核对的用户原话：" + json.dumps(_user_statements(user_texts), ensure_ascii=False)
    )


def _unique_keys(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("JSON 含重复字段")
    return obj


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _array(obj, field):
    val = obj.get(field)
    if not isinstance(val, list):
        raise ValueError(f"{field} 必须是数组")
    return val


def _partition(groups, refs):
    if not groups or any(not isinstance(g, list) or not g or
                         any(not isinstance(x, str) for x in g) for g in groups):
        raise ValueError("groups 须列出若干非空的稿号组")
    flat = [ref for g in groups for ref in g]
    if set(flat) != refs or len(flat) != len(refs):
        raise ValueError("groups 必须恰好覆盖每份入围原稿一次")
    return sorted(sorted(g) for g in groups)


def parse_receipt(text, frozen, user_texts, review=False, topics=None):
    """验证引用属于该稿与实际用户。默认值不能构成成员的核验确认。"""
    payload = text.strip() if isinstance(text, str) else ""
    lines = payload.splitlines()
    if len(lines) > 2 and lines[0].lower() in ("```json", "```") and lines[-1] == "```":
        payload = "\n".join(lines[1:-1])
    try:
        obj = json.loads(payload, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"无效的核验 JSON：{exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError("需要单个核验对象")
    drafts = frozen["drafts"]
    groups = _partition(_array(obj, "groups"), set(drafts))
    differences = []
    for item in _array(obj, "differences"):
        if not isinstance(item, dict) or item.get("dimension") not in DIMENSIONS:
            raise ValueError("差异事实须指定五维之一")
        quotes = item.get("quotes")
        if not isinstance(quotes, dict) or set(quotes) != set(drafts):
            raise ValueError("每项差异须逐稿提供引文")
        for ref, quote in quotes.items():
            if not _nonempty(quote) or (quote != UNKNOWN and quote not in drafts[ref]):
                raise ValueError(f"{ref} 的引文与冻结原文不符")
        difference = {"dimension": item["dimension"], "quotes": dict(quotes)}
        if "question" in item:
            if not _nonempty(item["question"]):
                raise ValueError("核实问题须列出具体事实")
            difference["question"] = item["question"].strip()
        differences.append(difference)
    for a, b in combinations(groups, 2):
        for x in a:
            for y in b:
                if drafts[x] == drafts[y] or not any(d["quotes"][x] != d["quotes"][y] for d in differences):
                    raise ValueError(f"{x} 与 {y} 拆组缺少逐稿差异证据")
    gaps = _array(obj, "gaps")
    if any(not _nonempty(g) for g in gaps):
        raise ValueError("待核查缺项必须是具体字段名")
    if "criterion" not in obj:
        raise ValueError("请明确是否有用户已明示准则")
    criterion = obj["criterion"]
    if criterion is not None:
        if not isinstance(criterion, dict):
            raise ValueError("准则须指明用户原话")
        statements = _user_statements(user_texts)
        quote = criterion.get("quote")
        confirmed_source = True
        if "id" in criterion:
            ref = criterion["id"]
            if not isinstance(ref, str) or ref not in statements:
                raise ValueError("准则编号未对应用户原话")
            full = statements[ref]
            if quote is not None and (not _nonempty(quote) or not _same_user_statement(full, quote)):
                raise ValueError("同时提交编号与准则引文时须保持整条原话的条件及含义")
            quote = full  # 投这项即明确确认所标出的整条原话及其限定条件。
        elif not _nonempty(quote) or not any(quote in t for t in user_texts if isinstance(t, str)):
            raise ValueError("准则引文未出现在用户原话中")
        else:
            # 兼容仅交引文的回执。只补齐本次指代和标点，不以任意子串推断同意完整条件。
            words = quote.strip().rstrip("。！？")
            sources = {s for s in statements.values() if words in s}
            if len(sources) == 1 and _same_user_statement(next(iter(sources)), quote):
                quote = sources.pop()
            elif not any(quote == t.strip() for t in user_texts if isinstance(t, str)):
                # 有出处但不完整或出处不唯一。保留原引文待核实，不能用截掉的限定或否定选稿。
                confirmed_source = False
        group = criterion.get("group")
        if not isinstance(group, list) or not all(isinstance(r, str) for r in group) or sorted(group) not in groups:
            raise ValueError("准则须唯一指向本席划定的一个完整组")
        criterion = {"quote": quote, "group": sorted(group)}
        if not confirmed_source:
            criterion["needs_source_confirmation"] = True
    receipt = {"groups": groups, "differences": differences, "gaps": list(dict.fromkeys(gaps)),
               "criterion": criterion}
    if review:
        stance = obj.get("stance")
        if stance not in ("确认核验", "撤回误读拆组", "维持拆组"):
            raise ValueError("复核须明确是否维持拆组")
        receipt["stance"] = stance
        for name in ("checks", "conflicts"):
            receipt[name] = []
            for c in _array(obj, name):
                if not isinstance(c, dict) or any(not _nonempty(c.get(k)) for k in ("field", "source", "finding")):
                    raise ValueError("事实核查须保留争议字段、可查出处和结论")
                entry = {k: c[k] for k in ("field", "source", "finding")}
                if name == "conflicts":
                    pair = c.get("refs")
                    if (not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(x, str) or x not in drafts for x in pair)
                            or pair[0] == pair[1]):
                        raise ValueError("争议事实须指明涉及的两个不同入围稿号")
                    entry["refs"] = sorted(pair)
                if "issue_id" in c or "position" in c:
                    ref = c.get("issue_id")
                    topic = (topics or {}).get(ref) if isinstance(ref, str) else None
                    if not topic:
                        raise ValueError("事实编号须来自本轮共同的核实问题")
                    if name == "conflicts":
                        if topic["refs"] != entry["refs"] or c.get("position") not in ("肯定", "否定"):
                            raise ValueError("争议事实编号、稿号及对该问题的立场必须对应")
                        entry["position"] = c["position"]
                    entry.update(issue_id=ref, issue_field=topic["field"])
                receipt[name].append(entry)
    return receipt


def _together(receipt, a, b):
    return any(a in group and b in group for group in receipt["groups"])


def _different_partitions(receipts, refs):
    return [(a, b) for a, b in combinations(refs, 2)
            if len({_together(r, a, b) for r in receipts.values()}) > 1]


def _intersection(receipts, refs):
    if not receipts:
        return [[ref] for ref in refs]
    partitions = [{ref: i for i, group in enumerate(r["groups"]) for ref in group}
                  for r in receipts.values()]
    sets = {}
    for ref in refs:
        sets.setdefault(tuple(p[ref] for p in partitions), []).append(ref)
    return list(sets.values())


def _criteria(receipts):
    result = []
    for r in receipts.values():
        if r["criterion"] and r["criterion"] not in result:
            result.append(r["criterion"])
    return result


def _unanimous_criterion(receipts, seats):
    if set(receipts) != set(seats):
        return None
    first = receipts[seats[0]]["criterion"]
    if first and not first.get("needs_source_confirmation") and all(r["criterion"] == first for r in receipts.values()):
        return first
    return None


def _opposed_reports(left, right):
    if UNCHECKED in (left["finding"].strip(), right["finding"].strip()):
        return False
    if "issue_id" in left or "issue_id" in right:
        return left.get("issue_id") == right.get("issue_id") and left["position"] != right["position"]
    left_name, right_name = left["field"].strip(), right["field"].strip()
    if left_name == right_name:
        return left["finding"].strip() != right["finding"].strip()
    # 旧回执只写自由文字：同稿对、同一出处、无附加限定的可用性问题，且答复明确相反。
    # 诸如单节点停机和整站中断的区别必须由各席用共同编号确认。
    availability = {"是否停机", "是否需要停机", "是否中断服务", "是否需要中断服务"}
    yes = {"需要停机", "会停机", "会中断服务", "需要中断服务"}
    no = {"无需停机", "不需要停机", "不会停机", "不会中断服务", "无需中断服务"}
    if left["source"] != right["source"] or not {left_name, right_name} <= availability:
        return False
    findings = {left["finding"].strip(), right["finding"].strip()}
    return bool(findings & yes and findings & no)


def evaluate(frozen, seats, receipts, invalid, reviews=None, clarification_used=False):
    """reviews=None 表示尚未核实；{} 表示已发出本次唯一核实但无人返回。"""
    refs = sorted(frozen["drafts"])
    seats = list(seats)
    if not seats or len(set(seats)) != len(seats):
        raise ValueError("核验必须使用原表决席位")
    if (set(receipts) & set(invalid) or (set(receipts) | set(invalid) | set(reviews or {})) - set(seats)):
        raise ValueError("核验回执的席位错误")
    effective = dict(receipts)
    effective.update(reviews or {})
    groups = _intersection(effective, refs)
    missing = [s for s in seats if s not in receipts and s not in invalid]
    missing_review = [] if reviews is None else [s for s in seats if s not in reviews]
    if missing or missing_review or (not receipts and not reviews):
        # 缺少确认时不可将任何稿隐藏在另一份稿背后。
        groups = [[ref] for ref in refs]
    scores = frozen["scores"]
    reps = [min(g, key=lambda ref: (scores[ref], ref)) for g in groups]
    comparison = {d: {ref: [] for ref in refs} for d in DIMENSIONS}
    for seat, record in effective.items():
        for d in record["differences"]:
            for ref, quote in d["quotes"].items():
                comparison[d["dimension"]][ref].append({"seat": seat, "quote": quote})
    seen_criteria = _criteria(receipts)
    for c in _criteria(effective):
        if c not in seen_criteria:
            seen_criteria.append(c)
    notes = []
    result = {"groups": groups, "representatives": reps, "selected": None, "criterion": "",
              "comparison": comparison, "criteria": seen_criteria, "notes": notes,
              "missing": list(dict.fromkeys(missing + missing_review)), "disputed_refs": [],
              "evidence": {s: r["differences"] for s, r in effective.items()},
              "checks": {s: r.get("checks", []) for s, r in effective.items()},
              "conflicts": {s: r.get("conflicts", []) for s, r in effective.items()}}

    def finish(action, code, reason, selected=None):
        return dict(result, action=action, reason_code=code, reason=reason, selected=selected)

    if missing:
        return finish("user", "unconfirmed", "核验未确认：缺少席位回执 " + "、".join(missing))

    disputed = _different_partitions(receipts, refs)
    gaps = {field for r in receipts.values() for field in r["gaps"]}
    if reviews is None:
        triggers = []
        if disputed:
            triggers.append("各席分组不一致")
        if invalid:
            triggers.append("补正后仍有不合规回执，须由其他席位核实")
        if seen_criteria and not _unanimous_criterion(receipts, seats):
            triggers.append("用户准则的适用性待共同确认")
        if gaps:
            triggers.append("须补查事实：" + "、".join(sorted(gaps)))
        if triggers:
            return finish("review", "verification", "；".join(triggers))
    else:
        if missing_review:
            silent_splitters = [s for s in missing_review if s in receipts and
                                any(not _together(receipts[s], a, b) for a, b in disputed)]
            if silent_splitters:
                notes.append("拆组方逾期未复核：" + "、".join(silent_splitters))
                result["disputed_refs"] = sorted({ref for pair in disputed for ref in pair})
                return finish("user", "fact_conflict", "事实分歧未核清 · 拆组方逾期未复核")
            return finish("user", "unconfirmed", "核验未确认：缺少有效复核回执 " + "、".join(missing_review))

        for seat in invalid:
            # 只计其他席位有原文证据的拆组。原提交者不能通过重复声明使无效拆组生效。
            supported = {pair for pair in combinations(refs, 2)
                         if any(not _together(r, *pair) for s, r in reviews.items() if s != seat)
                         and not _together(reviews[seat], *pair)}
            if supported:
                notes.append(f"{seat} 的不合规拆组原文已留档；其他席位核实后有引文支持的拆组：" +
                             "、".join("/".join(pair) for pair in sorted(supported)))
            else:
                notes.append(f"{seat} 的原不合规主张未采信，原文留档；不计为确认等价")
        if invalid:
            # 按稿对采信。有一对未获佐证时，不抹去该席对其他稿对与其他席共同确认的差异。
            apart = set()
            for a, b in combinations(refs, 2):
                endorsers = [s for s, r in reviews.items() if not _together(r, a, b)]
                if len(endorsers) >= 2 or any(s not in invalid for s in endorsers):
                    apart.add((a, b))
            neighbors = {}
            for ref in refs:
                equivalent = tuple(x for x in refs if tuple(sorted((x, ref))) not in apart)
                neighbors.setdefault(equivalent, []).append(ref)
            if any(list(neighborhood) != members for neighborhood, members in neighbors.items()):
                # 有人只佐证 A≠C，A/B 与 B/C 缺少能确定分区的依据。不可默认全等。
                result.update(groups=[[ref] for ref in refs], representatives=refs)
                return finish("user", "fact_conflict", "事实分歧未核清：已获佐证的拆组事实尚不能确定一致分区")
            groups = list(neighbors.values())
            reps = [min(g, key=lambda ref: (scores[ref], ref)) for g in groups]
            result.update(groups=groups, representatives=reps)
            retained = {s: r for s, r in reviews.items() if s not in invalid or
                        all(_together(r, a, b) or (a, b) in apart for a, b in combinations(refs, 2))}
        else:
            retained = reviews

        for s, original in receipts.items():
            prior_splits = [(a, b) for a, b in disputed if not _together(original, a, b)]
            if prior_splits:
                withdrew = any(_together(reviews[s], a, b) for a, b in prior_splits)
                expected = "撤回误读拆组" if withdrew else "维持拆组"
                if reviews[s]["stance"] != expected:
                    return finish("user", "fact_conflict", f"事实分歧未核清：{s} 未明确{expected}")
                if withdrew:
                    notes.append(f"{s} 核实原文后撤回误读拆组")
            if any(_together(original, a, b) for a, b in disputed):
                if not (reviews[s]["checks"] or reviews[s]["conflicts"]):
                    return finish("user", "fact_conflict", f"事实分歧未核清：{s} 未附核实原文或资料的答复")
        facts = [c for r in reviews.values() for c in r["checks"] + r["conflicts"]]
        answered_fields = {c["field"] for c in facts} | {c["issue_field"] for c in facts if "issue_field" in c}
        unanswered = gaps - answered_fields
        if unanswered or any(r["gaps"] for r in reviews.values()):
            outstanding = unanswered | {f for r in reviews.values() for f in r["gaps"]}
            return finish("user", "fact_conflict", "事实分歧未核清：" + "、".join(sorted(outstanding)))
        for c in facts:
            if c["finding"] == UNCHECKED:
                notes.append(f'{c["field"]}：{UNCHECKED}（核查来源：{c["source"]}）')

        # 已经同意拆组的成员仍可能对分组里的关键事实作出相反断言。用明示的争议字段
        # 与各席引证识别双方，不能把“分组相同”当作“事实一致”。
        contested = set()
        one_sided = set()
        for a, b in combinations(refs, 2):
            filed = [(s, c) for s, r in retained.items() for c in r["conflicts"] if c["refs"] == [a, b]]
            if not filed:
                continue
            confirmed = any(s != t and _opposed_reports(c, d)
                            for (s, c), (t, d) in combinations(filed, 2))
            (contested if confirmed else one_sided).update((a, b))
        if contested or one_sided:
            result["disputed_refs"] = sorted(contested | one_sided)
            if contested and not clarification_used:
                return finish("clarify", "fact_conflict", "事实分歧未核清：在线席位据原文仍维持关键事实冲突，退回作者澄清一次")
            return finish("user", "fact_conflict", "事实分歧未核清：保留双方引证及澄清记录")
        if any((c["field"] in gaps or c.get("issue_field") in gaps) and c["finding"].strip() == UNCHECKED
               for c in facts):
            return finish("user", "fact_conflict", "事实分歧未核清：影响分组的关键缺项在现有资料中仍无法查明")

    criterion = _unanimous_criterion(effective, seats)
    if seen_criteria and not criterion and reviews is not None:
        return finish("user", "tradeoff", "实质代价/后果权衡：用户既有准则存在适用歧义或未获各席确认")
    if len(groups) == 1:
        return finish("selected", "equivalent", "原稿执行后果等价，按冻结稿件的确定性排序选定代表稿", reps[0])
    if criterion and criterion["group"] in groups:
        result["criterion"] = criterion["quote"]
        return finish("selected", "criterion", "全体原表决席位确认用户已明示的准则唯一指向一组", reps[groups.index(criterion["group"])])
    return finish("user", "tradeoff", "实质代价/后果权衡：待用户选择本次执行稿")
