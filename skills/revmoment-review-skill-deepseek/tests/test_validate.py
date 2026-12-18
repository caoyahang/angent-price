#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_output.py 的自测。

1. 用《07_案例.md》的案例（数据包和输出成对）验证应全部通过。
2. 对案例做典型错误改动，验证每一项都能被拦下。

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
CASES_MD = os.path.join(BASE, "07_案例.md")


def load_cases():
    """返回 [(数据包, 输出)]，按案例顺序。"""
    blocks = [json.loads(b) for b in re.findall(r"```\n(.*?)```", open(CASES_MD, encoding="utf-8").read(), flags=re.S)]
    return [(blocks[i], blocks[i + 1]) for i in range(0, len(blocks), 2)]


def check(name, o, d, expect):
    """expect：应被拦下的序号列表。"""
    res, passed = validate(o, d)
    hits = [n for n, ok, _ in res if not ok]
    got = all(e in hits for e in expect) and not passed
    print("%s  期望拦下第 %s 项 -> %s（实际拦下 %s）" % ("OK  " if got else "BAD ", expect, name, hits))
    return 0 if got else 1


def run():
    cases = load_cases()
    bad = 0

    print("== 一、案例原样校验 ==")
    for i, (d, o) in enumerate(cases):
        res, passed = validate(o, d)
        print("案例%d（%s / %s）：%s" % (i + 1, o["step0_scope"]["moment_flag"], o["step3_result"]["conclusion"], "全部通过" if passed else "不通过"))
        for n, ok, note in res:
            if not ok:
                print("    第 %d 项：%s" % (n, note)); bad += 1

    print("\n== 二、案例一（满房溢价成功）的错误改动 ==")
    c1d, c1o = cases[0]
    for name, mut, expect in [
        ("删去 step7_memory", lambda o: o.pop("step7_memory"), [1]),
        ("基准价格写成第一次打标的 300（应为最后一次的 320）", lambda o: o["step1_records"].__setitem__("moment_base_price", 300), [3]),
        ("金额写成 1800（系统小模型为 1500）", lambda o: o["step4_excess"].__setitem__("amount", 1800), [7]),
        ("分量少写一个时段", lambda o: o["step4_excess"]["components"].pop(), [7]),
        ("来源写成公式", lambda o: o["step4_excess"].__setitem__("source", "公式"), [7]),
        ("入住率写成 94 并判为失败", lambda o: (o["step3_result"].__setitem__("occupancy", 94),
                                            o["step3_result"].__setitem__("conclusion", "失败"),
                                            o["step3_result"]["conditions"][0].__setitem__("met", False)), [3]),
        ("判为成功却不核算金额", lambda o: o["step4_excess"].update(applied=False, source=None, amount=0), [6]),
        ("采纳次数写成 2（数据包有 3 个价格时段）", lambda o: o["step0_scope"].__setitem__("adopted_change_count", 2), [3]),
        ("运行日期写成抵达日后第 3 天", lambda o: o.__setitem__("run_date", "2026-12-27"), [3]),
        ("四项校验中一项写 false", lambda o: o["step5_checks"][1].__setitem__("passed", False), [9]),
        ("四项校验少一项", lambda o: o["step5_checks"].pop(), [9]),
        ("成功原因写成了失败原因", lambda o: o["step6_attribution"].__setitem__("reasons", ["上探过猛"]), [10]),
        ("成功却把标识判为打得不对", lambda o: o["step6_attribution"].__setitem__("tag_correct", False), [10]),
        ("案例记忆里没有场景指纹", lambda o: o["step7_memory"].__setitem__("scene", ""), [11]),
        ("案例记忆里的金额与核算结果不一致", lambda o: o["step7_memory"]["excess"].__setitem__("amount", 0), [11]),
        ("标识写成规定之外的名字", lambda o: (o["step0_scope"].__setitem__("moment_flag", "满房"), o["step1_records"].__setitem__("moment_flag", "满房")), [3, 12]),
    ]:
        o = copy.deepcopy(c1o); mut(o); bad += check(name, o, c1d, expect)

    print("\n== 三、案例二至案例五的错误改动 ==")
    o = copy.deepcopy(cases[1][1]); o["step4_excess"].update(applied=True, source="系统小模型", amount=500)
    bad += check("失败案例却核算了金额", o, cases[1][0], [6])
    o = copy.deepcopy(cases[1][1]); o["step3_result"].update(conclusion="成功", conditions=[dict(o["step3_result"]["conditions"][0], met=True)])
    o["step4_excess"].update(applied=True, source="系统小模型", amount=0)
    bad += check("入住率 88% 却判为成功", o, cases[1][0], [5])
    o = copy.deepcopy(cases[1][1]); o["step6_attribution"].__setitem__("tag_correct", False)
    bad += check("失败原因不含识别误判，却把标识判为打得不对", o, cases[1][0], [10])
    o = copy.deepcopy(cases[1][1]); o["step6_attribution"].__setitem__("reasons", ["识别误判"])
    bad += check("归因写了识别误判，标识是否打得对的标记没有跟着改", o, cases[1][0], [10])
    o = copy.deepcopy(cases[2][1]); o["step4_excess"].__setitem__("amount", 2000); o["step7_memory"]["excess"].__setitem__("amount", 2000)
    bad += check("低价多收金额算错（应为 272 × 7 = 1904）", o, cases[2][0], [8])
    o = copy.deepcopy(cases[2][1]); o["step4_excess"]["components"][2].__setitem__("value", 275)
    bad += check("低价多收分量里的平均房价写错", o, cases[2][0], [8])
    o = copy.deepcopy(cases[2][1]); o["step3_result"]["conditions"][0].__setitem__("met", False)
    bad += check("入住房间数超过多收基准，条件却标为不满足", o, cases[2][0], [5])
    o = copy.deepcopy(cases[2][1]); o["step4_excess"].__setitem__("source", "系统小模型")
    bad += check("低价多收的来源写成了系统小模型", o, cases[2][0], [8])
    o = copy.deepcopy(cases[3][1]); o["step6_attribution"].__setitem__("tag_correct", False)
    bad += check("失败原因为降多了或降少了，却把标识判为打得不对", o, cases[3][0], [10])
    o = copy.deepcopy(cases[4][1]); o["step6_attribution"].update(reasons=["降多了或降少了"], tag_correct=False)
    bad += check("把识别误判改成别的原因，标识是否打得对的标记没有跟着改", o, cases[4][0], [10])

    print("\n== 四、案例六至案例九的错误改动，以及不应放行的情形 ==")
    o = copy.deepcopy(cases[5][1]); o["step2_data_check"].update(complete=True, missing_fields=[]); o["missing_fields"] = []
    bad += check("数据缺失却声称数据齐全", o, cases[5][0], [4])
    o = copy.deepcopy(cases[5][1]); o["step3_result"].__setitem__("conclusion", "成功")
    bad += check("数据缺失却给出了成败结论", o, cases[5][0], [4])
    o = copy.deepcopy(cases[5][1]); o["step6_attribution"].update(reasons=["时机选对"], tag_correct=True)
    bad += check("待补算却写了归因", o, cases[5][0], [4])
    o = copy.deepcopy(cases[5][1]); o["step5_checks"][0].__setitem__("passed", True)
    bad += check("待补算却把校验项写成通过", o, cases[5][0], [9])
    d = copy.deepcopy(cases[0][0]); d["full_house_excess"] = None
    bad += check("系统小模型没有结果，却仍判成功并给出金额", copy.deepcopy(cases[0][1]), d, [7])
    d = copy.deepcopy(cases[2][0]); d["online_avg_price"] = None
    bad += check("平均房价缺失，却仍核算低价多收金额", copy.deepcopy(cases[2][1]), d, [8])
    d = copy.deepcopy(cases[0][0]); d["occupied_rooms"] = 190
    bad += check("入住率与 实际出租房间数 ÷ 总房量 不符", copy.deepcopy(cases[0][1]), d, [5])
    for i, name, mut in [
        (6, "撤销后未重新打标，却按总结范围处理", lambda o: o["step0_scope"].update(in_scope=True, skip_reason=None)),
        (7, "未采纳调价，却按总结范围处理", lambda o: o["step0_scope"].update(in_scope=True, skip_reason=None)),
        (8, "从未打标，不总结的原因写错", lambda o: o["step0_scope"].__setitem__("skip_reason", "酒店未采纳调价")),
    ]:
        o = copy.deepcopy(cases[i][1]); mut(o)
        bad += check(name, o, cases[i][0], [2])
    o = copy.deepcopy(cases[6][1]); o["step4_excess"].update(applied=True, source="公式", amount=100)
    bad += check("不在总结范围却核算了金额", o, cases[6][0], [2])
    o = copy.deepcopy(cases[0][1]); o["step3_result"]["occupancy"] = None
    res, passed = validate(o, None)   # 不提供数据包，数值为空：应判为不通过，而不是程序出错
    bad += 0 if not passed else 1
    print("%s  入住率为空且未提供数据包 -> %s" % ("OK  " if not passed else "BAD ", "拦下" if not passed else "放行"))

    print("\n结果：%s" % ("全部符合预期" if bad == 0 else "有 %d 处不符合预期" % bad))
    sys.exit(0 if bad == 0 else 1)


if __name__ == "__main__":
    run()
