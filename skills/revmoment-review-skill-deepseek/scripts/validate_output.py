#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""收益时刻总结 skill 输出校验程序。

对照《规则文件 06：输出格式与校验》的 12 项清单，检查 DeepSeek 输出的 JSON。
系统侧在拿到模型输出后调用本程序，全部通过才把总结记录和案例记忆写入数据库。

用法：
    python3 validate_output.py --output 模型输出.json --input 数据包.json
    python3 validate_output.py --output 模型输出.json            # 只检查输出自身

退出码：0 全部通过；1 有不通过项；2 输入无法解析。
"""
import argparse
import json
import re
import sys
from datetime import date

MOMENTS = ("满房溢价", "低价多收", "无标识")
TAGGED = ("满房溢价", "低价多收")
CONCLUSIONS = ("成功", "失败", "待补算", "不总结")
SKIP_REASONS = ("标识已撤销且未重新打标", "酒店未采纳调价", "从未打标")
CHECKS = ("基线锁定", "口径统一", "成功前置", "记忆归档")
SOURCES = ("系统小模型", "公式")
REASONS = {
    "满房溢价": {
        "成功": ("切价到位", "市场外溢充足", "策略复现精准"),
        "失败": ("识别误判", "上探过猛", "回退过慢"),
    },
    "低价多收": {
        "成功": ("时机选对", "弹性判断准", "竞对没有跟随"),
        "失败": ("识别误判", "降多了或降少了", "竞对跟随", "收回太慢或太早"),
    },
}
MISJUDGE = "识别误判"
OCC_MIN = 60          # 低价多收成功要求入住率大于该值（百分数）
TOL = 0.05            # 数值比对容差
AMT_TOL = 0.5         # 金额比对容差（元）

# 判定成败必需的数据包字段：数据包中为空时，输出的缺失清单必须列出
REQUIRED_FIELDS = ("moment_base_price", "occupied_rooms", "total_rooms", "actual_occupancy",
                   "full_house_standard", "online_rooms", "more_pickup_base")
# 数据包字段 -> 输出中的位置，用于第 3 项数据一致性检查
FIELD_MAP = {
    "moment_base_price": ("step1_records", "moment_base_price"),
    "tag_changes": ("step1_records", "tag_changes"),
    "tag_evidence": ("step1_records", "tag_evidence"),
    "price_segments": ("step1_records", "price_segments"),
    "actual_occupancy": ("step3_result", "occupancy"),
    "full_house_standard": ("step3_result", "full_house_standard"),
    "online_rooms": ("step3_result", "online_rooms"),
    "more_pickup_base": ("step3_result", "more_pickup_base"),
}
STEPS = ("step0_scope", "step1_records", "step2_data_check", "step3_result",
         "step4_excess", "step5_checks", "step6_attribution", "step7_memory")
MEMORY_PARTS = ("scene", "execution", "result", "attribution")


class Report:
    def __init__(self):
        self.results = []

    def ok(self, no, note=""):
        self.results.append((no, True, note))

    def fail(self, no, note):
        self.results.append((no, False, note))

    def check(self, no, cond, ok_note, fail_note):
        self.ok(no, ok_note) if cond else self.fail(no, fail_note)


def is_empty(v):
    return v is None or (isinstance(v, (str, list, dict)) and len(v) == 0)


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def num_eq(a, b, tol=TOL):
    return is_num(a) and is_num(b) and abs(float(a) - float(b)) <= tol


def parse_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    return json.loads(text[start:])


def days_between(arrival_date, run_date):
    to_d = lambda s: date.fromisoformat(str(s)[:10])
    return (to_d(run_date) - to_d(arrival_date)).days


def met_map(S3):
    """条件名 -> 是否满足。"""
    return {c.get("name"): c.get("met") for c in (S3.get("conditions") or []) if isinstance(c, dict)}


def comp_map(comps):
    """分量名 -> 数值。"""
    return {c.get("name"): c.get("value") for c in (comps or []) if isinstance(c, dict)}


def expected_skip(flag, has_adopted):
    """不在总结范围时的原因；在范围内返回 None。"""
    if flag in TAGGED and has_adopted:
        return None
    if flag is None:
        return "从未打标"
    if flag == "无标识":
        return "标识已撤销且未重新打标"
    return "酒店未采纳调价"


def validate(out, data=None):
    """out：模型输出的字典；data：数据包字典，可为 None。返回 (results, passed)。"""
    r = Report()
    S0 = out.get("step0_scope") or {}
    S1 = out.get("step1_records") or {}
    S2 = out.get("step2_data_check") or {}
    S3 = out.get("step3_result") or {}
    S4 = out.get("step4_excess") or {}
    S5 = out.get("step5_checks") or []
    S6 = out.get("step6_attribution") or {}
    S7 = out.get("step7_memory") or {}
    D = data or {}
    has_data = data is not None

    flag, in_scope, skip = S0.get("moment_flag"), S0.get("in_scope"), S0.get("skip_reason")
    conc = S3.get("conclusion")
    amount, applied, source = S4.get("amount"), S4.get("applied"), S4.get("source")
    reasons, tag_ok = S6.get("reasons") or [], S6.get("tag_correct")
    miss = out.get("missing_fields") or []
    complete = S2.get("complete") is True and not miss
    d_flag = D.get("moment_flag") if has_data else flag
    d_segs = D.get("price_segments") if has_data else (S1.get("price_segments") or [])
    d_segs = d_segs or []

    # ---------- 1 八个步骤字段都存在且不为空 ----------
    missing_steps = [k for k in STEPS if is_empty(out.get(k))]
    r.check(1, not missing_steps, "八个步骤字段齐全", "缺少或为空的步骤字段：" + "、".join(missing_steps))

    # ---------- 2 总结范围 ----------
    expect_skip = expected_skip(d_flag, bool(d_segs))
    expect_in = expect_skip is None
    if bool(in_scope) != expect_in or skip != expect_skip:
        r.fail(2, "抵达日标识为 %r、采纳调价 %d 次，in_scope 应为 %s、skip_reason 应为 %r；当前 in_scope=%r、skip_reason=%r" % (
            d_flag, len(d_segs), expect_in, expect_skip, in_scope, skip))
    elif not in_scope:
        r.check(2, conc == "不总结" and amount is None and applied is False and reasons == [] and tag_ok is None
                and S6.get("outcome") == "不总结",
                "不在总结范围（%s），不生成总结" % skip,
                "不在总结范围的日期：conclusion 和 outcome 应为不总结，金额为 null、applied 为 false、原因为空、tag_correct 为 null")
    else:
        r.ok(2, "在总结范围内：标识 %s，采纳调价 %d 次" % (flag, len(d_segs)))

    # ---------- 3 输出数值与数据包一致 ----------
    extra = []
    if has_data:
        for f, (s, k) in FIELD_MAP.items():
            if D.get(f) is None or f in miss or (not in_scope and s == "step3_result"):
                continue
            got = (out.get(s) or {}).get(k)
            same = (got == D.get(f)) if isinstance(D.get(f), list) else num_eq(got, D.get(f))
            if not same:
                extra.append("%s：输出 %r，数据包 %r" % (f, got, D.get(f)))
        for f in ("hotel_id", "arrival_date", "run_date"):
            if D.get(f) is not None and out.get(f) != D.get(f):
                extra.append("%s：输出 %r，数据包 %r" % (f, out.get(f), D.get(f)))
        if S0.get("moment_flag") != d_flag or S1.get("moment_flag") != d_flag:
            extra.append("moment_flag：输出 %r / %r，数据包 %r" % (S0.get("moment_flag"), S1.get("moment_flag"), d_flag))
        if not num_eq(S0.get("adopted_change_count"), len(d_segs)):
            extra.append("adopted_change_count：输出 %r，数据包的价格时段数为 %d" % (S0.get("adopted_change_count"), len(d_segs)))
        if D.get("run_date") and D.get("arrival_date"):
            gap = days_between(D["arrival_date"], D["run_date"])
            if gap != 1:
                extra.append("run_date 应为抵达日的次日，数据包中两者相差 %d 天" % gap)
    for e in extra:
        r.fail(3, e)
    if has_data and not extra:
        r.ok(3, "输出数值与数据包一致")

    # ---------- 9 四项防虚增校验 ----------
    names = [c.get("name") for c in S5 if isinstance(c, dict)]
    flags = [c.get("passed") for c in S5 if isinstance(c, dict)]
    if in_scope and complete:
        cond = len(S5) == 4 and set(names) == set(CHECKS) and all(f is True for f in flags)
        note = "四项校验齐全且全部通过"
    else:
        cond = len(S5) == 4 and set(names) == set(CHECKS) and all(f is None for f in flags)
        note = "未做核算，四项校验填 null"
    r.check(9, cond, note, "step5_checks 应恰好包含 %s 四项，passed 为 %s；当前 %r" % (
        "、".join(CHECKS), "true" if in_scope and complete else "null", S5))

    if in_scope:
        # ---------- 4 数据缺失 ----------
        miss_out = S2.get("missing_fields") or []
        hidden = [f for f in REQUIRED_FIELDS if has_data and D.get(f) is None and f not in miss]
        if complete:
            cond, note = not hidden, "数据齐全"
        else:
            cond = (conc == "待补算" and set(miss_out) == set(miss) and bool(miss) and amount is None
                    and applied is False and reasons == [] and tag_ok is None and not hidden)
            note = "数据缺失时 conclusion 应为待补算，不核算金额、不写归因，step2 的缺失清单与 missing_fields 相同"
        if hidden:
            note += "；数据包中为空的字段未列入缺失清单：" + "、".join(hidden)
        r.check(4, cond, "数据缺失时输出待补算并列出缺失项" if not complete else "数据齐全", note)

        if complete:
            occ, std = S3.get("occupancy"), S3.get("full_house_standard")
            rooms, base = S3.get("online_rooms"), S3.get("more_pickup_base")
            got = met_map(S3)
            success = False
            exp = {}
            if flag == "满房溢价":
                exp = {"实际入住率达到满房标准": is_num(occ) and is_num(std) and occ >= std}
                success = all(exp.values())
            elif flag == "低价多收":
                exp = {"公开市场散客入住房间数超过多收基准": is_num(rooms) and is_num(base) and rooms > base,
                       "入住率大于 60%": is_num(occ) and occ > OCC_MIN}
                success = all(exp.values())

            # ---------- 5 成败判定 ----------
            wrong = [k for k in exp if k not in got or got.get(k) is not exp[k]]
            cond = flag in TAGGED and conc in ("成功", "失败") and (conc == "成功") == success and not wrong
            note = "失败"
            if has_data and is_num(D.get("occupied_rooms")) and is_num(D.get("total_rooms")) and D.get("total_rooms") > 0:
                if not num_eq(occ, D["occupied_rooms"] / D["total_rooms"] * 100):
                    cond = False
                    note = "入住率应为 实际出租房间数 ÷ 总房量 = %.2f%%" % (D["occupied_rooms"] / D["total_rooms"] * 100)
            if cond:
                r.ok(5, "成败判定正确：%s" % conc)
            else:
                if note == "失败":
                    note = "条件应为 %r，conclusion 应为 %s；当前条件标记 %r、conclusion %r" % (
                        exp, "成功" if success else "失败", got, conc)
                r.fail(5, note)

            # ---------- 6 成功前置 ----------
            if success:
                cond = applied is True and source in SOURCES and is_num(amount)
                note = "成功案例应核算超额收益"
            else:
                cond = applied is False and source is None and num_eq(amount, 0)
                note = "失败案例不核算超额收益：applied 应为 false、source 为 null、amount 为 0"
            r.check(6, cond, "成功前置正确" if success else "失败案例未核算金额", note)

            # ---------- 7 满房溢价超额收益 ----------
            if flag != "满房溢价" or not success:
                r.ok(7, "不适用")
            elif not has_data:
                r.check(7, source == "系统小模型" and bool(S4.get("components")),
                        "未提供数据包，只检查来源为系统小模型", "满房溢价的超额收益应来自系统小模型，且带有各分量")
            else:
                ex = D.get("full_house_excess")
                if not isinstance(ex, dict) or not is_num(ex.get("amount")):
                    r.fail(7, "数据包中没有系统小模型的计算结果，应输出待补算并把 full_house_excess 列入缺失项")
                else:
                    r.check(7, source == "系统小模型" and num_eq(amount, ex.get("amount"), AMT_TOL)
                            and S4.get("components") == ex.get("components"),
                            "满房溢价超额收益与系统小模型的结果一致",
                            "满房溢价应原样写入系统小模型的结果：金额 %r、分量 %r；当前金额 %r、分量 %r" % (
                                ex.get("amount"), ex.get("components"), amount, S4.get("components")))

            # ---------- 8 低价多收超额收益 ----------
            if flag != "低价多收" or not success:
                r.ok(8, "不适用")
            elif not has_data:
                r.ok(8, "未提供数据包，不核对金额")
            else:
                avg = D.get("online_avg_price")
                if not is_num(avg):
                    r.fail(8, "数据包中没有公开市场散客实际平均房价，应输出待补算并把 online_avg_price 列入缺失项")
                else:
                    expect_amt = avg * (rooms - base)
                    cm = comp_map(S4.get("components"))
                    need = {"入住房间数": rooms, "多收基准": base, "平均房价": avg}
                    bad = [k for k in need if not num_eq(cm.get(k), need[k])]
                    r.check(8, source == "公式" and num_eq(amount, expect_amt, AMT_TOL) and not bad,
                            "低价多收超额收益计算正确",
                            "金额应为 平均房价 ×（入住房间数 − 多收基准）= %.2f；分量 %s 不符；当前金额 %r、分量 %r" % (
                                expect_amt, bad or "无", amount, S4.get("components")))

            # ---------- 10 归因结论 ----------
            allowed = REASONS.get(flag, {}).get(conc, ())
            cond = (S6.get("outcome") == conc and bool(reasons) and all(x in allowed for x in reasons)
                    and tag_ok is (MISJUDGE not in reasons) and not is_empty(S6.get("conclusion")))
            r.check(10, cond, "归因结论取值正确，标识是否打得对的标记一致",
                    "outcome 应为 %r，reasons 至少一条且在 %s 之内；tag_correct 应为 %s（失败原因为%s含\"%s\"）；当前 outcome=%r、reasons=%r、tag_correct=%r" % (
                        conc, "/".join(allowed), MISJUDGE not in reasons, "" if MISJUDGE in reasons else "不", MISJUDGE,
                        S6.get("outcome"), reasons, tag_ok))

            # ---------- 11 案例记忆 ----------
            ex7 = S7.get("excess")
            cond = (all(not is_empty(S7.get(k)) for k in MEMORY_PARTS) and isinstance(ex7, dict)
                    and num_eq((ex7 or {}).get("amount"), amount) and (ex7 or {}).get("components") == S4.get("components"))
            r.check(11, cond, "案例记忆五部分齐全，核算结果一致",
                    "案例记忆应包含场景指纹、执行记录、结果判定、成败归因四段文字，excess 的金额和分量应与 step4 相同")

        else:
            for n in (5, 6, 7, 8, 10, 11):
                r.ok(n, "不适用：待补算")
    else:
        for n in (4, 5, 6, 7, 8, 10, 11):
            r.ok(n, "不适用：不在总结范围")

    # ---------- 12 取值 ----------
    r.check(12, (flag is None or flag in MOMENTS) and conc in CONCLUSIONS and (skip is None or skip in SKIP_REASONS)
            and (source is None or source in SOURCES) and isinstance(applied, bool),
            "各字段的取值合规",
            "moment_flag=%r、conclusion=%r、skip_reason=%r、source=%r、applied=%r，取值不合规" % (flag, conc, skip, source, applied))

    passed = all(ok for _, ok, _ in r.results)
    r.results.sort(key=lambda x: x[0])
    return r.results, passed


def main():
    ap = argparse.ArgumentParser(description="收益时刻总结 skill 输出校验")
    ap.add_argument("--output", required=True, help="模型输出的 JSON 文件，或包含该 JSON 的文本文件")
    ap.add_argument("--input", help="数据包 JSON 文件，提供后执行数据一致性检查")
    a = ap.parse_args()
    try:
        out = parse_json(open(a.output, encoding="utf-8").read())
        data = parse_json(open(a.input, encoding="utf-8").read()) if a.input else None
    except Exception as e:
        print("无法解析输入：%s" % e)
        sys.exit(2)

    results, passed = validate(out, data)
    for no, ok, note in results:
        print("%s 第 %2d 项  %s" % ("PASS" if ok else "FAIL", no, note))
    fails = [x for x in results if not x[1]]
    print("\n共 %d 项，通过 %d 项，不通过 %d 项" % (len(results), len(results) - len(fails), len(fails)))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
