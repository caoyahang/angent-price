#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_output.py 的自测。

1. 用《06_案例.md》的案例（数据包和输出成对）验证应全部通过。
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
CASES_MD = os.path.join(BASE, "06_案例.md")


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
        print("案例%d（%s / %s）：%s" % (i + 1, o["step6_moment"]["result"], o["step7_record"]["action"], "全部通过" if passed else "不通过"))
        for n, ok, note in res:
            if not ok:
                print("    第 %d 项：%s" % (n, note)); bad += 1

    print("\n== 二、案例一（满房溢价打标）的错误改动 ==")
    d1 = cases[0][0]
    for name, mut, expect in [
        ("删去 step6_moment", lambda o: o.pop("step6_moment"), [1]),
        ("把 pace 进度写成 82（数据包是 85）", lambda o: o["step2_operating"].__setitem__("pace", 82), [3]),
        ("trend_up 改为 false", lambda o: o["step3_competitor"].__setitem__("trend_up", False), [4]),
        ("evidence 只留两条", lambda o: o["step4_market"].__setitem__("evidence", o["step4_market"]["evidence"][:2]), [5]),
        ("四条件仍满足却输出无标识", lambda o: (o["step6_moment"].__setitem__("result", "无标识"),
                                              o["step7_record"].__setitem__("action", "无变化")), [7]),
        ("基准价格写成 305（应为当前 OTA 价格 300）", lambda o: o["step7_record"].__setitem__("moment_base_price", 305), [12]),
        ("已打标却把动作写成维持", lambda o: o["step7_record"].__setitem__("action", "维持"), [11]),
        ("距抵达写成 31 天却仍在处理", lambda o: o["step0_scope"].__setitem__("days_to_arrival", 31), [2, 3]),
    ]:
        o = copy.deepcopy(cases[0][1]); mut(o); bad += check(name, o, d1, expect)

    print("\n== 三、案例二至案例五的错误改动 ==")
    o = copy.deepcopy(cases[1][1]); o["step6_moment"]["watching"] = False
    bad += check("条件不齐却没有注明观察中", o, cases[1][0], [10])
    o = copy.deepcopy(cases[1][1]); o["step6_moment"]["conditions"][1]["met"] = False
    bad += check("满房概率 93% 却标为不满足", o, cases[1][0], [7])
    o = copy.deepcopy(cases[2][1]); o["step6_moment"]["result"] = "无标识"; o["step7_record"]["action"] = "无变化"
    o["step7_record"]["moment_base_price"] = None
    bad += check("降价有效却输出无标识", o, cases[2][0], [8])
    o = copy.deepcopy(cases[2][1]); o["step6_moment"]["conditions"][2]["met"] = False
    bad += check("降价无效却仍打低价多收标识", o, cases[2][0], [8])
    o = copy.deepcopy(cases[3][1]); o["step6_moment"]["result"] = "低价多收"; o["step7_record"].update(action="打标", moment_base_price=300)
    o["step6_moment"]["conditions"][0]["met"] = True
    bad += check("入住率 45% 却打低价多收标识", o, cases[3][0], [8, 9])
    o = copy.deepcopy(cases[4][1]); o["step6_moment"]["result"] = "满房溢价"; o["step7_record"].update(action="打标", moment_base_price=300)
    bad += check("数据缺失却打了标识", o, cases[4][0], [6])
    o = copy.deepcopy(cases[4][1]); o["missing_fields"] = []
    bad += check("数据缺失却没有列出缺失项", o, cases[4][0], [6])
    o = copy.deepcopy(cases[4][1]); o["missing_fields"] = []
    o["step5_data_check"].update(complete=True, missing_fields=[])
    bad += check("数据包里有空值却声称数据齐全", o, cases[4][0], [6])

    print("\n== 四、案例六至案例九的错误改动，以及不应崩溃的情形 ==")
    o = copy.deepcopy(cases[5][1]); o["step7_record"]["action"] = "维持"; o["step6_moment"]["result"] = "满房溢价"
    bad += check("pace 进度不足却没有撤销", o, cases[5][0], [7, 11])
    o = copy.deepcopy(cases[5][1]); o["step6_moment"]["failed_conditions"] = []
    bad += check("撤销时没有列出不成立的条件", o, cases[5][0], [11])
    o = copy.deepcopy(cases[5][1]); o["step7_record"]["moment_base_price"] = None
    bad += check("撤销时丢掉了档案中的基准价格", o, cases[5][0], [12])
    o = copy.deepcopy(cases[6][1]); o["step7_record"]["action"] = "打标"
    bad += check("条件仍成立，应维持却写成打标", o, cases[6][0], [11])
    o = copy.deepcopy(cases[7][1]); o["step7_record"]["moment_base_price"] = 300
    bad += check("重新打标时沿用了旧基准价格 300（应按本次 OTA 价格 315 重新锁定）", o, cases[7][0], [12])
    o = copy.deepcopy(cases[7][1]); o["step7_record"]["action"] = "无变化"
    bad += check("条件成立却没有重新打标", o, cases[7][0], [11])
    o = copy.deepcopy(cases[7][1]); o["step6_moment"]["result"] = "观察中"
    bad += check("标识取值写成了规定之外的名字", o, cases[7][0], [13])
    o = copy.deepcopy(cases[8][1]); o["step0_scope"]["in_scope"] = True; o["step7_record"]["action"] = "无变化"
    bad += check("距抵达 31 天却按扫描范围内的日期处理", o, cases[8][0], [2])
    o = copy.deepcopy(cases[0][1]); o["step2_operating"]["forecast_occupancy"] = None
    res, passed = validate(o, None)   # 不提供数据包，数值为空：应判为不通过，而不是程序出错
    bad += 0 if not passed else 1
    print("%s  预测入住率为空且未提供数据包 -> %s" % ("OK  " if not passed else "BAD ", "拦下" if not passed else "放行"))

    print("\n结果：%s" % ("全部符合预期" if bad == 0 else "有 %d 处不符合预期" % bad))
    sys.exit(0 if bad == 0 else 1)


if __name__ == "__main__":
    run()
