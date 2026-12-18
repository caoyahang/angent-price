#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画像计算与校验的自测。

运行：python3 tests/test_profile.py
"""
import copy
import json
import os
import subprocess
import sys
import tempfile

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(BASE, "scripts"))
from validate_profile import validate  # noqa: E402

CONCLUSIONS = {
    "seasonality": {"text": "旺季为 6 至 9 月和 12 月，淡季为 1 至 3 月。", "evidence": ["旺季月份入住率 0.83 至 0.90", "12 个月平均入住率 0.7525"]},
    "recent_state": {"text": "上月为平月。", "evidence": ["上月入住率 0.72", "平均入住率 0.7525"]},
    "competitive_position": {"text": "本酒店价格介于两家竞争酒店之间。", "evidence": ["比 C01 低 8.81 元", "比 C02 高 33.17 元"]},
    "cycle_pattern": {"text": "周末和假日入住率更高，临期预订占比高。", "evidence": ["周末比工作日高 0.1358", "假日比平日高 0.0884"]},
}


def main():
    bad = 0
    t = tempfile.mkdtemp()
    inp, prof = os.path.join(t, "in.json"), os.path.join(t, "profile.json")
    subprocess.run([sys.executable, os.path.join(BASE, "tests", "make_sample_input.py"), "--output", inp], check=True)
    subprocess.run([sys.executable, os.path.join(BASE, "scripts", "compute_profile.py"), "--input", inp, "--output", prof], check=True)
    p = json.load(open(prof, encoding="utf-8"))

    def case(name, obj, req, expect_fail=None):
        nonlocal bad
        res, passed = validate(obj, req)
        fails = sorted({n for n, ok, _ in res if not ok})
        good = passed if expect_fail is None else (not passed and expect_fail in fails)
        bad += 0 if good else 1
        print("%s %s -> %s" % ("OK  " if good else "BAD ", name, "全部通过" if passed else "不通过项 %s" % fails))

    case("计算结果原样校验", p, False)
    q = copy.deepcopy(p); q["conclusions"] = CONCLUSIONS
    case("带结论的最终画像", q, True)
    q = copy.deepcopy(p)
    case("要求结论但未写结论", q, True, 7)
    q = copy.deepcopy(p); q["conclusions"] = CONCLUSIONS; q["conclusions"]["seasonality"]["evidence"] = ["旺季很旺"]
    case("结论依据没有数值", q, True, 7)
    q = copy.deepcopy(p); q["months_covered"] = 11
    case("months_covered 与序列长度不一致", q, False, 3)
    q = copy.deepcopy(p); q["annual"]["segments"][0]["share"] = 0.9
    case("细分市场占比合计不为 1", q, False, 4)
    q = copy.deepcopy(p); q["updated_date"] = "2026-12-02"
    case("更新日期不是 1 日", q, False, 2)
    q = copy.deepcopy(p); q["competition"]["series"] = q["competition"]["series"][:10]
    case("抵达日序列不完整", q, False, 5)
    q = copy.deepcopy(p); q["cycle_features"]["dba3_share"]["fri_sun"] = 1.4
    case("DBA 占比越界", q, False, 6)
    q = copy.deepcopy(p); q.pop("competition")
    case("缺少竞争态势", q, False, 1)

    # 新店：只有 5 个月数据
    d = json.load(open(inp, encoding="utf-8")); d["months"] = d["months"][-5:]
    inp2 = os.path.join(t, "in2.json"); json.dump(d, open(inp2, "w", encoding="utf-8"), ensure_ascii=False)
    subprocess.run([sys.executable, os.path.join(BASE, "scripts", "compute_profile.py"), "--input", inp2, "--output", prof], check=True)
    case("新店只有 5 个月数据", json.load(open(prof, encoding="utf-8")), False)

    print("\n结果：%s" % ("全部符合预期" if bad == 0 else "有 %d 处不符合预期" % bad))
    sys.exit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
