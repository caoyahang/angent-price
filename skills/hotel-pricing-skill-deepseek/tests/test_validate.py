#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_output.py 的自测。

1. 用《06_案例.md》的六个案例（配合同样的模拟数据包）验证应全部通过。
2. 对案例做典型错误改动，验证每一项都能被拦下，其中包含盯盘规则（第 13 项）。

运行：python3 tests/test_validate.py
"""
import copy
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
from validate_output import validate  # noqa: E402

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CASES_MD = os.path.join(BASE, "06_案例.md")

NO_WATCH = {"moment_base_price": None, "adjust_rounds": 0, "hours_since_adjust": None, "price_before_last_adjust": None,
            "observed_pickup": None, "baseline_pickup_recent": None, "baseline_pickup_forecast": None,
            "baseline_pickup_seasonal": None, "competitor_followed_drop": None}


def case_outputs():
    src = open(CASES_MD, encoding="utf-8").read()
    return [json.loads(b) for b in re.findall(r"```\n(.*?)```", src, flags=re.S)]


def data_packages():
    """与案例一至案例六的输入一致的模拟数据包。"""
    bands1 = [{"band": "-20元", "price": 280, "pickup": 52}, {"band": "0元", "price": 300, "pickup": 41},
              {"band": "+20元", "price": 320, "pickup": 33}, {"band": "+40元", "price": 340, "pickup": 12}]
    bands2 = [{"band": "0元", "price": 300, "pickup": 22}, {"band": "-20元", "price": 280, "pickup": 36},
              {"band": "-40元", "price": 260, "pickup": 50}]
    bands3 = [{"band": "0元", "price": 300, "pickup": 14}, {"band": "-20元", "price": 280, "pickup": 17},
              {"band": "-40元", "price": 260, "pickup": 19}]
    p1 = dict(hotel_id="DEMO-001", current_date="2026-12-16", arrival_date="2026-12-24", weekday="星期四",
              moment_flag="满房溢价", forecast_occupancy=96, full_house_prob=93, pace=85,
              available_rooms=200, otb_total=170, otb_online=40, online_pickup_task=35,
              more_pickup_base=None, ota_price=300, last_recommendation=300,
              competitor_prices=[288, 300, 312], low_tier_competitor_max_price=None,
              similar_days=[], last_band="0元", pickup_by_band=bands1, hours_to_arrival=192)
    p2 = dict(hotel_id="DEMO-001", current_date="2026-12-16", arrival_date="2026-12-18", weekday="星期五",
              moment_flag="低价多收", forecast_occupancy=66, full_house_prob=50, pace=60,
              available_rooms=150, otb_total=70, otb_online=12, online_pickup_task=30,
              more_pickup_base=25, ota_price=300, last_recommendation=300,
              competitor_prices=[308, 303, 295], low_tier_competitor_max_price=295,
              similar_days=[], last_band="0元", pickup_by_band=bands2, hours_to_arrival=48)
    p3 = dict(hotel_id="DEMO-001", current_date="2026-12-16", arrival_date="2026-12-19", weekday="星期六",
              moment_flag="无标识", forecast_occupancy=45, full_house_prob=10, pace=35,
              available_rooms=120, otb_total=40, otb_online=8, online_pickup_task=20,
              more_pickup_base=20, ota_price=300, last_recommendation=300,
              competitor_prices=[303, 300, 297], low_tier_competitor_max_price=None,
              similar_days=[], last_band="0元", pickup_by_band=bands3, hours_to_arrival=72)
    p5 = dict(hotel_id="DEMO-001", current_date="2026-12-18", arrival_date="2026-12-20", weekday="星期日",
              moment_flag="满房溢价", forecast_occupancy=97, full_house_prob=94, pace=86,
              available_rooms=200, otb_total=180, otb_online=50, online_pickup_task=20,
              more_pickup_base=None, ota_price=315, last_recommendation=315,
              competitor_prices=[312, 324, 330], low_tier_competitor_max_price=None,
              similar_days=[], last_band="0元",
              pickup_by_band=[{"band": "0元", "price": 300, "pickup": 41}, {"band": "+20元", "price": 320, "pickup": 33},
                              {"band": "+40元", "price": 340, "pickup": 12}],
              moment_base_price=300, adjust_rounds=1, hours_since_adjust=8, price_before_last_adjust=300,
              hours_to_arrival=56, observed_pickup=6, baseline_pickup_recent=5, baseline_pickup_forecast=6,
              baseline_pickup_seasonal=4, competitor_followed_drop=None)
    p6 = dict(hotel_id="DEMO-001", current_date="2026-12-18", arrival_date="2026-12-20", weekday="星期日",
              moment_flag="低价多收", forecast_occupancy=68, full_house_prob=50, pace=55,
              available_rooms=150, otb_total=95, otb_online=14, online_pickup_task=30,
              more_pickup_base=25, ota_price=270, last_recommendation=270,
              competitor_prices=[295, 290, 282], low_tier_competitor_max_price=300,
              similar_days=[], last_band="0元",
              pickup_by_band=[{"band": "0元", "price": 300, "pickup": 22}, {"band": "-15元", "price": 285, "pickup": 30},
                              {"band": "-30元", "price": 270, "pickup": 44}],
              moment_base_price=300, adjust_rounds=2, hours_since_adjust=24, price_before_last_adjust=285,
              hours_to_arrival=40, observed_pickup=18, baseline_pickup_recent=22, baseline_pickup_forecast=20,
              baseline_pickup_seasonal=19, competitor_followed_drop=True)
    return [dict(p1, **NO_WATCH), dict(p2, **NO_WATCH), dict(p3, **NO_WATCH), None, p5, p6]


def check(name, o, d, expect):
    """expect：应被拦下的序号列表。返回是否同时满足"拦下了这些项"。"""
    res, passed = validate(o, d)
    hits = [n for n, ok, _ in res if not ok]
    got = all(e in hits for e in expect) and not passed
    print("%s  期望拦下第 %s 项 -> %s（实际拦下 %s）" % ("OK  " if got else "BAD ", expect, name, hits))
    return 0 if got else 1


def run():
    outs = case_outputs()
    datas = data_packages()
    bad = 0

    print("== 一、六个案例原样校验（共 %d 个案例）==" % len(outs))
    for i, o in enumerate(outs):
        res, passed = validate(o, datas[i])
        fails = [(n, note) for n, ok, note in res if not ok]
        print("案例%d（%s）：%s" % (i + 1, o["step7_pricing"]["action"], "全部通过" if passed else "不通过"))
        for n, note in fails:
            print("    第 %d 项：%s" % (n, note)); bad += 1

    print("\n== 二、案例一的错误改动 ==")
    base = outs[0]
    for name, mut, expect in [
        ("删去 step5_inventory", lambda o: o.pop("step5_inventory"), [1]),
        ("库存算错：online_sellable 改为 40", lambda o: o["step5_inventory"].__setitem__("online_sellable", 40), [3]),
        ("trend_up 改为 false", lambda o: o["step3_market"].__setitem__("trend_up", False), [4]),
        ("evidence 只留两条", lambda o: o["step3_market"].__setitem__("evidence", o["step3_market"]["evidence"][:2]), [5]),
        ("选了进单量 12 的 +40 元档", lambda o: o["step7_pricing"].__setitem__("chosen_band", "+40元"), [7]),
        ("向上破价却把推荐价格降到 OTA 以下 290", lambda o: o["step9_price"].__setitem__("recommended_price", 290), [7]),
        ("推荐价格改为 320，超过 5% 上限", lambda o: (o["step9_price"].__setitem__("recommended_price", 320),
                                                      o["step9_price"].__setitem__("capped", False)), [10]),
        ("needs_push 改为 false", lambda o: o["step8_direction"].__setitem__("needs_push", False), [11]),
        ("满房概率写成 95（数据包是 93）", lambda o: o["step2_operating"].__setitem__("full_house_prob", 95), [14]),
        ("未调整过却写成处于盯盘", lambda o: o["step6_watch"].__setitem__("applicable", True), [13]),
    ]:
        o = copy.deepcopy(base); mut(o); bad += check(name, o, datas[0], expect)

    print("\n== 三、案例二、三、四的错误改动 ==")
    o = copy.deepcopy(outs[1]); o["step9_price"]["recommended_price"] = 260
    bad += check("低价多收推荐价格 260 低于下限 265.5", o, datas[1], [8])
    o = copy.deepcopy(outs[1]); o["step6_watch"]["moment_base_price"] = 380
    o["step9_price"]["recommended_price"] = 270
    bad += check("低价多收首次定价 270 低于累计降幅下限 380×85%=323", o, datas[1], [8])
    o = copy.deepcopy(outs[2]); o["step7_pricing"]["action"] = "向下破价"
    bad += check("无标识却向下破价", o, datas[2], [9])
    o = copy.deepcopy(outs[3]); o["step7_pricing"]["action"] = "向上破价"
    bad += check("超过 T+90 却给出定价动作", o, None, [2])

    print("\n== 四、盯盘规则（案例五、案例六）的错误改动 ==")
    o = copy.deepcopy(outs[4]); o["step6_watch"]["normal_level"] = 4
    bad += check("正常水平写成 4（三种基线最高值是 6，需对照数据包才能发现）", o, datas[4], [14])
    o = copy.deepcopy(outs[4]); o["step6_watch"]["result"] = "做错了"
    bad += check("进单不低于正常水平却写做错了", o, datas[4], [13])
    o = copy.deepcopy(outs[4]); o["step6_watch"]["hours_since_adjust"] = 4; o["step9_price"]["recommended_price"] = 315
    o["step8_direction"].update(needs_push=False, direction="维持", change_pct=0)
    bad += check("距上次调整 4 小时未到窗口却继续提价（result 仍为做对了）", o, datas[4], [13, 14])
    o = copy.deepcopy(outs[4]); o["step6_watch"]["hours_to_arrival"] = 8
    bad += check("距入住 8 小时应停止调整却没有停止", o, datas[4], [13, 14])
    o = copy.deepcopy(outs[4]); o["step6_watch"]["cumulative_change_pct"] = 25
    bad += check("累计涨幅写成 25%", o, datas[4], [13])
    o = copy.deepcopy(outs[5]); o["step6_watch"]["stop"] = False
    o["step9_price"]["recommended_price"] = 265; o["step8_direction"]["needs_push"] = True
    bad += check("竞对跟降应停止调整却又降了 5 元", o, datas[5], [13])
    o = copy.deepcopy(outs[5]); o["step6_watch"]["competitor_followed_drop"] = False; o["step6_watch"]["stop"] = True
    bad += check("竞对没有跟降却写了止损", o, datas[5], [13, 14])

    print("\n结果：%s" % ("全部符合预期" if bad == 0 else "有 %d 处不符合预期" % bad))
    sys.exit(0 if bad == 0 else 1)


if __name__ == "__main__":
    run()
