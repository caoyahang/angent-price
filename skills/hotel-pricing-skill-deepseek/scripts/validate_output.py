#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定价 agent 输出校验程序。

对照《规则文件 05：输出格式与校验》的 13 项清单，检查 DeepSeek 输出的 JSON。
系统侧在拿到模型输出后调用本程序，全部通过才推送价格。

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
ACTION_BY_MOMENT = {
    "满房溢价": ("向上破价",),
    "低价多收": ("向下破价",),
    "无标识": ("维持常规价差带和价格带",),
}
SUPPLY_DEMAND = ("供不应求", "供需平衡", "供过于求")
WINDOWS = ("T+0～T+1", "T+2～T+7", "T+8～T+30", "T+31～T+90", "超过 T+90")
# 盯盘参数（规则文件 09）
WATCH_MOMENTS = ("满房溢价", "低价多收")
WATCH_WINDOW = {"满房溢价": 8, "低价多收": 24}
WATCH_MAX_ROUNDS = 5
WATCH_MIN_HOURS = 12
WATCH_CUM_UP = 20.0
WATCH_CUM_DOWN = 15.0
TOL = 0.05  # 金额比较的容差，单位元

# 数据包字段 -> 输出中的位置，用于第 12 项和第 14 项数据一致性检查
FIELD_MAP = {
    "moment_flag": ("step1_date", "moment_flag"),
    "forecast_occupancy": ("step2_operating", "forecast_occupancy"),
    "full_house_prob": ("step2_operating", "full_house_prob"),
    "pace": ("step2_operating", "pace"),
    "otb_total": ("step2_operating", "otb_total"),
    "otb_online": ("step2_operating", "otb_online"),
    "online_pickup_task": ("step2_operating", "online_pickup_task"),
    "ota_price": ("step2_operating", "ota_price"),
    "last_recommendation": ("step8_direction", "last_recommendation"),
    "adjust_rounds": ("step6_watch", "round"),
    "hours_since_adjust": ("step6_watch", "hours_since_adjust"),
    "hours_to_arrival": ("step6_watch", "hours_to_arrival"),
    "moment_base_price": ("step6_watch", "moment_base_price"),
    "observed_pickup": ("step6_watch", "observed_pickup"),
    "competitor_followed_drop": ("step6_watch", "competitor_followed_drop"),
    "available_rooms": ("step5_inventory", "available_rooms"),
}


class Report:
    def __init__(self):
        self.results = []  # (序号, 是否通过, 说明)

    def ok(self, no, note=""):
        self.results.append((no, True, note))

    def fail(self, no, note):
        self.results.append((no, False, note))

    def check(self, no, cond, ok_note, fail_note):
        self.ok(no, ok_note) if cond else self.fail(no, fail_note)


def is_empty(v):
    return v is None or (isinstance(v, (str, list, dict)) and len(v) == 0)


def num_eq(a, b):
    """数值按容差比较；非数值（如标识文字）按相等比较。"""
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return a is not None and b is not None and abs(float(a) - float(b)) <= TOL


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

def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def watch_errors(W, flag, S2, S8, S9, data):
    """第 13 项：盯盘规则（规则文件 09）。返回不满足之处的说明列表。"""
    errs = []
    rounds = W.get("round")
    applicable = flag in WATCH_MOMENTS and is_num(rounds) and rounds >= 1
    ota, price, push = S2.get("ota_price"), S9.get("recommended_price"), S8.get("needs_push")
    if not applicable:
        if W.get("applicable") is not False or W.get("result") != "不适用":
            errs.append("不处于盯盘时，applicable 应为 false 且 result 为不适用")
        return errs
    if W.get("applicable") is not True:
        errs.append("处于盯盘时 applicable 应为 true")
    wh = WATCH_WINDOW[flag]
    if W.get("window_hours") != wh:
        errs.append("window_hours 应为 %d，当前 %r" % (wh, W.get("window_hours")))
    h, ha = W.get("hours_since_adjust"), W.get("hours_to_arrival")
    reached = is_num(h) and h >= wh
    if bool(W.get("window_reached")) != reached:
        errs.append("window_reached 应为 %s（距上次调整 %r 小时，窗口 %d 小时）" % (reached, h, wh))
    base = W.get("moment_base_price")
    cum = round((ota - base) / base * 100, 1) if is_num(ota) and is_num(base) and base else None
    if cum is not None and not num_eq(W.get("cumulative_change_pct"), cum):
        errs.append("cumulative_change_pct 输出 %r，应为 (%s - %s) / %s = %.1f%%" % (W.get("cumulative_change_pct"), ota, base, base, cum))
    obs, normal = W.get("observed_pickup"), W.get("normal_level")
    hold = is_num(price) and is_num(ota) and abs(price - ota) <= TOL
    reasons = []
    if flag == "满房溢价":
        if is_num(rounds) and rounds >= WATCH_MAX_ROUNDS:
            reasons.append("已达最多调整 %d 轮" % WATCH_MAX_ROUNDS)
        if is_num(ha) and ha < WATCH_MIN_HOURS:
            reasons.append("距入住不到 %d 小时" % WATCH_MIN_HOURS)
        if cum is not None and cum >= WATCH_CUM_UP:
            reasons.append("累计涨幅达到 %d%%" % WATCH_CUM_UP)
    else:
        if cum is not None and cum <= -WATCH_CUM_DOWN:
            reasons.append("累计降幅达到 %d%%" % WATCH_CUM_DOWN)
        if W.get("competitor_followed_drop") is True:
            reasons.append("竞对跟降")
    if reasons:
        if W.get("stop") is not True:
            errs.append("已触发止损（%s），stop 应为 true" % "、".join(reasons))
        if not W.get("stop_reason"):
            errs.append("触发止损时 stop_reason 不能为空")
        if W.get("next_move") != "停止调整":
            errs.append("触发止损时 next_move 应为停止调整")
        if not hold or push:
            errs.append("触发止损时推荐价格应等于当前 OTA 价格 %s 且 needs_push=false" % ota)
        return errs
    if W.get("stop") is not False:
        errs.append("未触发止损，stop 应为 false")
    if not reached:
        if W.get("result") != "未到观测窗口" or W.get("next_move") != "保持价格":
            errs.append("未到观测窗口时 result 应为未到观测窗口、next_move 应为保持价格")
        if not hold or push:
            errs.append("未到观测窗口时推荐价格应等于当前 OTA 价格 %s 且 needs_push=false" % ota)
        return errs
    if not (is_num(obs) and is_num(normal)):
        errs.append("到达观测窗口后 observed_pickup 和 normal_level 必须有数值")
        return errs
    if flag == "满房溢价":
        right = obs >= normal
        expect_move = "继续试探提价" if right else "退回涨幅的一半"
    else:
        right = obs > normal
        expect_move = None if right else "保持价格"
    result = "做对了" if right else "做错了"
    if W.get("result") != result:
        errs.append("进单 %s、正常水平 %s，result 应为%s" % (obs, normal, result))
    move = W.get("next_move")
    if flag == "满房溢价":
        if move != expect_move:
            errs.append("next_move 应为%s，当前 %r" % (expect_move, move))
        if not right and not (is_num(price) and price < ota - TOL):
            errs.append("做错了应退回涨幅的一半，推荐价格应低于当前 OTA 价格 %s" % ota)
    else:
        if right and move not in ("再降一步观察", "收回价格"):
            errs.append("做对了 next_move 应为再降一步观察或收回价格，当前 %r" % move)
        if not right:
            if move != "保持价格":
                errs.append("做错了 next_move 应为保持价格，当前 %r" % move)
            if not hold or push:
                errs.append("做错了应保持价格，推荐价格应等于当前 OTA 价格 %s 且 needs_push=false" % ota)
    return errs


def validate(out, data=None):
    """out：模型输出的字典；data：数据包字典，可为 None。返回 (results, passed)。"""
    r = Report()
    S0, S1, S2 = out.get("step0_trigger") or {}, out.get("step1_date") or {}, out.get("step2_operating") or {}
    S3, S4, S5 = out.get("step3_market") or {}, out.get("step4_similar_days") or {}, out.get("step5_inventory") or {}
    W = out.get("step6_watch") or {}
    S7, S8, S9 = out.get("step7_pricing") or {}, out.get("step8_direction") or {}, out.get("step9_price") or {}

    # ---------- 1 十个步骤字段都存在且不为空 ----------
    missing = [k for k in ("step0_trigger", "step1_date", "step2_operating", "step3_market", "step4_similar_days",
                           "step5_inventory", "step6_watch", "step7_pricing", "step8_direction", "step9_price")
               if is_empty(out.get(k))]
    r.check(1, not missing, "十个步骤字段齐全", "缺少或为空的步骤字段：" + "、".join(missing))

    # ---------- 2 超过 T+90 ----------
    days = S0.get("days_to_arrival")
    should_price = S0.get("should_price")
    action = S7.get("action")
    over = isinstance(days, (int, float)) and days > 90
    cond = (not over) or (should_price is False and action == "不推荐价格")
    r.check(2, cond, "T+90 规则满足", "距抵达 %s 天超过 T+90，应 should_price=false 且 action=不推荐价格" % days)
    if not over and S0.get("window") not in WINDOWS:
        r.fail(2, "window 取值不在规定的五个区间内：%r" % S0.get("window"))

    if not over:
        # ---------- 3 库存 ----------
        av, otb, sell = S5.get("available_rooms"), S5.get("otb_total"), S5.get("online_sellable")
        calc = str(S5.get("calc") or "")
        nums = re.findall(r"-?\d+(?:\.\d+)?", calc)
        cond = num_eq(sell, (av or 0) - (otb or 0)) and len(nums) >= 3 and nums[0] == str(av) and nums[1] == str(otb)
        r.check(3, cond, "库存算式一致", "online_sellable 应等于 %s - %s，且 calc 中写有算式" % (av, otb))

        # ---------- 4 趋势抬升 ----------
        chg = [c for c in (S3.get("competitor_change") or []) if isinstance(c, (int, float))]
        expect_up = len(chg) >= 2 and chg[-1] > 0 and chg[-2] > 0
        r.check(4, bool(S3.get("trend_up")) == expect_up, "trend_up 与价格变化一致",
                "trend_up=%r，但最近两次变化为 %r" % (S3.get("trend_up"), chg[-2:]))

        # ---------- 5 供需依据 ----------
        ev = S3.get("evidence") or []
        weak = [e for e in ev if not re.search(r"\d", str(e))]
        r.check(5, len(ev) >= 3 and not weak, "供需依据不少于三条且均含数值",
                "evidence 需至少三条且每条含数值；当前 %d 条，缺数值 %d 条" % (len(ev), len(weak)))
        if S3.get("supply_demand") not in SUPPLY_DEMAND:
            r.fail(5, "supply_demand 取值不在三档之内：%r" % S3.get("supply_demand"))

        # ---------- 6 时刻与动作 ----------
        flag = S1.get("moment_flag")
        moment = S7.get("moment")
        allowed = ACTION_BY_MOMENT.get(flag, ())
        r.check(6, flag in MOMENTS and moment == flag and action in allowed,
                "时刻与动作对应正确：%s / %s" % (flag, action),
                "moment_flag=%r、moment=%r、action=%r，三者应一致且对应关系正确" % (flag, moment, action))

        bands = {b.get("band"): b for b in (S4.get("pickup_by_band") or []) if isinstance(b, dict)}
        chosen = bands.get(S7.get("chosen_band")) or {}

        # ---------- 7 满房溢价 ----------
        if flag == "满房溢价":
            if action == "向上破价":
                ota7, price7 = S2.get("ota_price"), S9.get("recommended_price")
                notes7 = []
                cond = chosen.get("pickup") is not None and sell is not None and chosen["pickup"] >= sell
                if not cond:
                    notes7.append("所选档位统计进单量 %r 应不低于库存 %r" % (chosen.get("pickup"), sell))
                if not (isinstance(ota7, (int, float)) and isinstance(price7, (int, float)) and price7 >= ota7 - TOL):
                    cond = False
                    notes7.append("向上破价推荐价格 %r 不应低于现行 OTA 价格 %r" % (price7, ota7))
                r.check(7, cond, "所选档位统计进单量不低于库存，且向上破价不降价", "；".join(notes7))
            else:
                r.check(7, S7.get("chosen_band") == S4.get("last_band"), "未破价，维持常规价差带",
                        "未破价时 chosen_band 应为常规价差带 %r" % S4.get("last_band"))
        else:
            r.ok(7, "不适用")

        # ---------- 8 低价多收下限 ----------
        if flag == "低价多收":
            floor, price = S9.get("floor_min"), S9.get("recommended_price")
            base = W.get("moment_base_price")
            if base is None and data:
                base = data.get("moment_base_price")
            ok = isinstance(floor, (int, float)) and isinstance(price, (int, float)) and price >= floor - TOL
            note = "floor_min=%r，recommended_price=%r，价格不应低于下限" % (floor, price)
            if isinstance(base, (int, float)) and base > 0:
                cum_floor = float(base) * (100.0 - WATCH_CUM_DOWN) / 100.0
                if not isinstance(price, (int, float)) or price < cum_floor - TOL:
                    ok = False
                    note += "；累计降幅不超过 %d%%，推荐价格不应低于标识基准价格 %s × 85%% = %.2f" % (
                        WATCH_CUM_DOWN, base, cum_floor)
            r.check(8, ok, "推荐价格不低于下限", note)
        else:
            r.ok(8, "不适用")

        # ---------- 9 无标识 ----------
        if flag == "无标识":
            r.check(9, action == "维持常规价差带和价格带", "维持常规价差带和价格带", "无标识时 action 应为维持常规价差带和价格带，当前 %r" % action)
        else:
            r.ok(9, "不适用")

        # ---------- 10 涨幅上限 ----------
        ota, price, cap = S2.get("ota_price"), S9.get("recommended_price"), S9.get("cap_max")
        cap_calc = (ota or 0) * 1.05
        cond = isinstance(price, (int, float)) and isinstance(ota, (int, float)) and isinstance(cap, (int, float))
        if cond:
            cond = num_eq(cap, cap_calc) and (price <= ota + TOL or price <= cap + TOL) and price <= cap_calc + TOL
        r.check(10, cond, "涨幅不超过 5%", "cap_max 应为 %s × 1.05 = %.2f，且推荐价格不高于该值" % (ota, cap_calc))

        # ---------- 11 是否推送 ----------
        last = S8.get("last_recommendation")
        pair_ok = isinstance(price, (int, float)) and isinstance(last, (int, float))
        expect_push = (abs(price - last) > TOL) if pair_ok else None
        cond = pair_ok and bool(S8.get("needs_push")) == expect_push
        r.check(11, cond, "needs_push 与推荐价格、上一次推荐的关系一致",
                "needs_push=%r，但推荐价格 %r 与上一次推荐 %r 的关系应为 %r" % (
                    S8.get("needs_push"), price, last, expect_push))

        # ---------- 13 盯盘规则 ----------
        r13 = watch_errors(W, flag, S2, S8, S9, data)
        r.check(13, not r13, "盯盘规则满足", "；".join(r13))

    # ---------- 12 缺失字段 ----------
    miss = out.get("missing_fields") or []
    used = []
    for f in miss:
        path = FIELD_MAP.get(f)
        if path and not is_empty(out.get(path[0], {}).get(path[1])):
            used.append(f)
    r.check(12, not used, "缺失字段未被填值", "以下字段在 missing_fields 中，但输出里却使用了数值：" + "、".join(used))

    # ---------- 附加：输出数值与数据包一致（防止编造） ----------
    extra = []
    if data:
        for f, (s, k) in FIELD_MAP.items():
            if f in miss or f not in data or data.get(f) is None:
                continue
            if not num_eq(out.get(s, {}).get(k), data.get(f)):
                extra.append("%s：输出 %r，数据包 %r" % (f, out.get(s, {}).get(k), data.get(f)))
        if data.get("low_tier_competitor_max_price") is not None and flag == "低价多收" and isinstance(S9.get("floor_min"), (int, float)):
            floor_calc = data["low_tier_competitor_max_price"] * 0.9
            if not num_eq(S9["floor_min"], floor_calc):
                extra.append("floor_min：输出 %r，应为低阶竞争酒店最高价格 × 90%% = %.2f" % (S9["floor_min"], floor_calc))
        # 盯盘：正常水平应为三种基线的最高值
        bl = [b for b in (data.get("baseline_pickup_recent"), data.get("baseline_pickup_forecast"), data.get("baseline_pickup_seasonal")
                          ) if isinstance(b, (int, float))]
        if bl and W.get("applicable") and not is_empty(W.get("normal_level")) and not num_eq(W.get("normal_level"), max(bl)):
            extra.append("normal_level：输出 %r，应为三种基线中的最高值 %r" % (W.get("normal_level"), max(bl)))
    for e in extra:
        r.fail(14, e)
    if data and not extra:
        r.ok(14, "输出数值与数据包一致")

    # 不推荐价格时不应给出价格
    if over and S9.get("recommended_price") is not None:
        r.fail(2, "超过 T+90 时 recommended_price 应为 null")

    passed = all(ok for _, ok, _ in r.results)
    r.results.sort(key=lambda x: x[0])
    return r.results, passed


def main():
    ap = argparse.ArgumentParser(description="定价 agent 输出校验")
    ap.add_argument("--output", required=True, help="模型输出的 JSON 文件，或包含该 JSON 的文本文件")
    ap.add_argument("--input", help="数据包 JSON 文件，提供后执行附加的数据一致性检查")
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
