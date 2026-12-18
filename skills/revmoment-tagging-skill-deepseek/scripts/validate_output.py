#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""收益时刻打标 skill 输出校验程序。

对照《规则文件 05：输出格式与校验》的 13 项清单，检查 DeepSeek 输出的 JSON。
系统侧在拿到模型输出后调用本程序，全部通过才把标识写入档案。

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
ACTIONS = ("打标", "维持", "撤销", "无变化", "不处理")
SUPPLY_DEMAND = ("供不应求", "供需平衡", "供过于求")
SCAN_MIN_DAYS, SCAN_MAX_DAYS = 0, 30
TOL = 0.05

# 阈值取自参数表的默认值；参数表调整时同步修改这里，或由系统在调用时覆盖
FULL_HOUSE_PROB_MIN = 90   # 满房概率须大于该值
PACE_MIN = 80              # pace 进度须大于该值
OCC_BORDER = 60            # 预测入住率分界，须超过该值才可能低价多收

# 数据包字段 -> 输出中的位置，用于第 3 项数据一致性检查
FIELD_MAP = {
    "weekday": ("step1_date", "weekday"),
    "forecast_occupancy": ("step2_operating", "forecast_occupancy"),
    "full_house_prob": ("step2_operating", "full_house_prob"),
    "pace": ("step2_operating", "pace"),
    "otb_total": ("step2_operating", "otb_total"),
    "otb_online": ("step2_operating", "otb_online"),
    "ota_price": ("step2_operating", "ota_price"),
    "high_tier_price_change": ("step3_competitor", "high_tier_change"),
    "current_moment_flag": ("step6_moment", "previous_flag"),
}
STEPS = ("step0_scope", "step1_date", "step2_operating", "step3_competitor",
         "step4_market", "step5_data_check", "step6_moment", "step7_record")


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


def num_eq(a, b):
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return is_num(a) and is_num(b) and abs(float(a) - float(b)) <= TOL


def parse_json(text):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    return json.loads(text[start:])


def days_between(current_date, arrival_date):
    to_d = lambda s: date.fromisoformat(str(s)[:10])
    return (to_d(arrival_date) - to_d(current_date)).days


def met_map(M):
    """条件名 -> 是否满足。"""
    return {c.get("name"): c.get("met") for c in (M.get("conditions") or []) if isinstance(c, dict)}


def expected_full_flags(S2, up, reach_full):
    """满房溢价四个条件的应有取值。返回 (名称->bool, 是否全满足)。

    reach_full：预测入住率是否达到满房标准，由调用处算好传入。
    数值为空时按不满足处理，不抛异常。
    """
    prob, pace = S2.get("full_house_prob"), S2.get("pace")
    f = {
        "预测达到满房标准": bool(reach_full),
        "满房概率": is_num(prob) and prob > FULL_HOUSE_PROB_MIN,
        "pace 进度": is_num(pace) and pace > PACE_MIN,
        "高阶竞对价格趋势抬升": up is True,
    }
    return f, all(f.values())


# 判断标识必需的数据包字段：数据包中为空时，输出的缺失清单必须列出
REQUIRED_FIELDS = ("forecast_occupancy", "full_house_prob", "pace", "high_tier_price_change")


def validate(out, data=None):
    """out：模型输出的字典；data：数据包字典，可为 None。返回 (results, passed)。"""
    r = Report()
    S0 = out.get("step0_scope") or {}
    S1 = out.get("step1_date") or {}
    S2 = out.get("step2_operating") or {}
    S3 = out.get("step3_competitor") or {}
    S4 = out.get("step4_market") or {}
    S5 = out.get("step5_data_check") or {}
    M = out.get("step6_moment") or {}
    R = out.get("step7_record") or {}
    result, prev, action = M.get("result"), M.get("previous_flag"), R.get("action")

    # ---------- 1 八个步骤字段都存在且不为空 ----------
    missing_steps = [k for k in STEPS if is_empty(out.get(k))]
    r.check(1, not missing_steps, "八个步骤字段齐全", "缺少或为空的步骤字段：" + "、".join(missing_steps))

    # ---------- 2 扫描范围 ----------
    days = S0.get("days_to_arrival")
    in_scope = is_num(days) and SCAN_MIN_DAYS <= days <= SCAN_MAX_DAYS
    if bool(S0.get("in_scope")) != in_scope:
        r.fail(2, "距抵达 %s 天，in_scope 应为 %s" % (days, in_scope))
    elif not in_scope and (result != "无标识" or action != "不处理"):
        r.fail(2, "不在扫描范围内的日期，result 应为无标识且 action 为不处理")
    else:
        r.ok(2, "扫描范围 %d 天，%s" % (days, "在范围内" if in_scope else "不在范围内，不处理"))

    miss = out.get("missing_fields") or []
    complete = S5.get("complete") is True and not miss

    if in_scope:
        # 数据包里的满房标准并入 S2，供条件核对使用
        S2 = dict(S2, full_house_standard=(data or {}).get("full_house_standard", S2.get("full_house_standard")))

        # ---------- 4 趋势抬升 ----------
        chg = [c for c in (S3.get("high_tier_change") or []) if is_num(c)]
        expect_up = len(chg) >= 2 and chg[-1] > 0 and chg[-2] > 0
        r.check(4, bool(S3.get("trend_up")) == expect_up, "trend_up 与高阶竞对价格变化一致",
                "trend_up=%r，但高阶竞对最近两次变化为 %r" % (S3.get("trend_up"), chg[-2:]))

        if complete:
            # ---------- 5 供需依据 ----------
            ev = S4.get("evidence") or []
            weak = [e for e in ev if not re.search(r"\d", str(e))]
            r.check(5, len(ev) >= 3 and not weak and S4.get("supply_demand") in SUPPLY_DEMAND,
                    "供需结论在三档之内，依据不少于三条且均含数值",
                    "supply_demand 需为 %s 之一；evidence 需至少三条且每条含数值，当前 %d 条，缺数值 %d 条" % (
                        "/".join(SUPPLY_DEMAND), len(ev), len(weak)))

            occ, std_v = S2.get("forecast_occupancy"), S2.get("full_house_standard")
            reach_full = is_num(occ) and is_num(std_v) and occ >= std_v
            flags, full_ok = expected_full_flags(S2, expect_up, reach_full)
            low_candidate = is_num(occ) and occ > OCC_BORDER and not reach_full
            got = met_map(M)
            failed = M.get("failed_conditions") or []

            # ---------- 7 满房溢价 ----------
            cond = (result == "满房溢价") == full_ok
            wrong = [k for k in flags if k in got and got.get(k) is not flags[k]]
            cond = cond and not wrong
            if cond and result == "满房溢价":
                cond = not wrong and all(k in got for k in flags)
            r.check(7, cond, "满房溢价标识与四个条件一致",
                    "满房四条件的取值应为 %r，result 应为%s；当前条件标记 %r、result %r" % (
                        flags, "满房溢价" if full_ok else "无标识", got, result))

            # ---------- 8 低价多收 ----------
            eff = got.get("降价有效")
            if low_candidate and prev not in TAGGED:
                cond = (result == "低价多收") == (eff is True) and (result != "低价多收" or failed == [])
            else:
                cond = result != "低价多收" or (prev == "低价多收" and eff is True)
            r.check(8, cond, "低价多收标识与条件一致",
                    "预测入住率 %s、降价有效 %r，result 为 %r，三者不一致" % (occ, eff, result))

            # ---------- 9 预测入住率不超过分界 ----------
            if is_num(occ) and occ <= OCC_BORDER:
                r.check(9, result == "无标识" and M.get("watching") is not True, "入住率不超过分界，判为无标识",
                        "预测入住率 %s 不超过 %d，result 应为无标识且不处于观察中，当前 %r" % (occ, OCC_BORDER, result))
            else:
                r.ok(9, "不适用")

            # ---------- 10 观察中 ----------
            expect_watch = reach_full and not full_ok and prev not in TAGGED
            r.check(10, bool(M.get("watching")) == expect_watch, "观察中标记与条件一致",
                    "预测达到满房标准为 %s、满房四条件全满足为 %s，watching 应为 %s，当前 %r" % (
                        reach_full, full_ok, expect_watch, M.get("watching")))

            # ---------- 11 复检、撤销与打标动作 ----------
            if prev in TAGGED:
                if (prev == "满房溢价" and full_ok) or (prev == "低价多收" and low_candidate and eff is True):
                    ok_move = action == "维持" and result == prev
                    note = "条件仍成立，应维持 %s" % prev
                else:
                    ok_move = action == "撤销" and result == "无标识" and bool(failed)
                    note = "条件不再全部成立，应撤销为无标识并列出不成立的条件"
                r.check(11, ok_move, "复检动作正确：%s" % action, "%s，当前 action=%r、result=%r" % (note, action, result))
            else:
                if result in TAGGED:
                    ok_move = action == "打标" and failed == []
                    note = "应打标为 %s" % result
                else:
                    ok_move = action == "无变化" and result == "无标识"
                    note = "应输出无标识、无变化"
                r.check(11, ok_move, "打标动作正确：%s" % action, "%s，当前 action=%r、result=%r" % (note, action, result))

            # ---------- 12 标识基准价格 ----------
            base, ota = R.get("moment_base_price"), S2.get("ota_price")
            db_base = (data or {}).get("moment_base_price")
            if action == "打标":
                expect_base = ota
                note = "打标时的基准价格应为本次 OTA 现行价格 %s" % expect_base
            else:
                expect_base = db_base
                note = "未打标，基准价格应沿用档案中的 %s" % db_base
            r.check(12, (base is None and expect_base is None) or num_eq(base, expect_base),
                    "标识基准价格正确：%s" % base, "%s，当前 %r" % (note, base))

        # ---------- 6 数据缺失 ----------
        miss_out = S5.get("missing_fields") or []
        # 数据包里必需字段为空、输出却没有列入缺失清单的，属于隐瞒数据缺失
        hidden = [f for f in REQUIRED_FIELDS if data is not None and data.get(f) is None and f not in miss]
        cond = complete or (result == "无标识" and action in ("无变化", "撤销") and M.get("watching") is not True
                            and set(miss_out) == set(miss) and bool(miss))
        cond = cond and not hidden
        note = "数据缺失时应输出无标识、不处于观察中，且 step5 的缺失清单与 missing_fields 相同"
        if hidden:
            note += "；数据包中为空的字段未列入缺失清单：" + "、".join(hidden)
        r.check(6, cond, "数据缺失时判为无标识并列出缺失项" if not complete else "数据齐全", note)

        # ---------- 13 标识取值互斥 ----------
        r.check(13, result in MOMENTS and (prev is None or prev in MOMENTS) and action in ACTIONS,
                "标识取值为三种之一，动作取值正确",
                "result=%r、previous_flag=%r、action=%r，取值不合规" % (result, prev, action))

    # ---------- 3 输出数值与数据包一致（不在扫描范围内的日期数值字段填 null，不做比对） ----------
    extra = []
    if data and in_scope:
        for f, (s, k) in FIELD_MAP.items():
            if f in miss or f not in data or data.get(f) is None:
                continue
            same = (out.get(s, {}).get(k) == data.get(f)) if isinstance(data.get(f), list) \
                else num_eq(out.get(s, {}).get(k), data.get(f))
            if not same:
                extra.append("%s：输出 %r，数据包 %r" % (f, out.get(s, {}).get(k), data.get(f)))
        d = days_between(data["current_date"], data["arrival_date"]) if data.get("current_date") and data.get("arrival_date") else None
        if d is not None and not num_eq(days, d):
            extra.append("days_to_arrival：输出 %r，数据包日期计算为 %r" % (days, d))
    for e in extra:
        r.fail(3, e)
    if data and not in_scope:
        d = days_between(data["current_date"], data["arrival_date"])
        r.check(3, num_eq(days, d), "不在扫描范围内的日期，距抵达日天数与数据包一致",
                "days_to_arrival：输出 %r，数据包日期计算为 %r" % (days, d))
    elif data and not extra:
        r.ok(3, "输出数值与数据包一致")

    passed = all(ok for _, ok, _ in r.results)
    r.results.sort(key=lambda x: x[0])
    return r.results, passed


def main():
    ap = argparse.ArgumentParser(description="收益时刻打标 skill 输出校验")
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
