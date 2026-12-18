#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""酒店经营画像的校验程序。

对照《规则文件 03：输出格式与校验》检查画像 JSON。数据部分由 compute_profile.py 生成，
结论部分由 AI 撰写；--require-conclusions 用于检查带结论的最终画像。

用法：
    python3 validate_profile.py --profile 画像.json [--require-conclusions]
退出码：0 全部通过；1 有不通过项；2 输入无法解析。
"""
import argparse
import calendar
import json
import re
import sys
from datetime import date

TOL_SHARE = 0.01
CONCLUSIONS = ("seasonality", "recent_state", "competitive_position", "cycle_pattern")
REQUIRED = ("hotel_id", "room_count", "updated_date", "period_start", "period_end", "months_covered",
            "annual", "last_month", "competition", "cycle_features")


def is_empty(v):
    return v is None or (isinstance(v, (str, list, dict)) and len(v) == 0)


def validate(p, require_conclusions=False):
    res = []  # (序号, 是否通过, 说明)

    def ck(no, cond, ok, bad):
        res.append((no, bool(cond), ok if cond else bad))

    miss = [k for k in REQUIRED if is_empty(p.get(k))]
    ck(1, not miss, "必填字段齐全", "缺少或为空的字段：" + "、".join(miss))
    if miss:
        return res, False

    upd = date.fromisoformat(str(p["updated_date"])[:10])
    end = date.fromisoformat(str(p["period_end"])[:10])
    y, m = (upd.year - 1, 12) if upd.month == 1 else (upd.year, upd.month - 1)
    ck(2, upd.day == 1 and (end.year, end.month) == (y, m) and end.day == calendar.monthrange(y, m)[1],
       "更新日期为每月 1 日，统计到上一个完整自然月", "更新日期应为每月 1 日，且统计区间应截止到上一个自然月的月末")

    a = p["annual"]
    months = a.get("months") or []
    ck(3, len(months) == p["months_covered"] and 1 <= len(months) <= 12,
       "月度序列长度与 months_covered 一致", "months 有 %d 项，months_covered 为 %r，应在 1 至 12 个月之间" % (len(months), p["months_covered"]))
    bad_m = [x["month"] for x in months if x.get("occupancy") is not None and not 0 <= x["occupancy"] <= 1]
    ck(3, not bad_m, "各月入住率在 0 至 1 之间", "入住率越界的月份：" + "、".join(bad_m))

    shares = [s["share"] for s in a.get("segments") or [] if s.get("share") is not None]
    ck(4, shares and abs(sum(shares) - 1) <= TOL_SHARE, "细分市场占比合计为 1",
       "细分市场占比合计为 %.4f，应约为 1" % (sum(shares) or 0))
    lm_shares = [s["share"] for s in p["last_month"].get("segments") or [] if s.get("share") is not None]
    ck(4, lm_shares and abs(sum(lm_shares) - 1) <= TOL_SHARE, "上月细分市场占比合计为 1",
       "上月细分市场占比合计为 %.4f，应约为 1" % (sum(lm_shares) or 0))
    ck(4, p["last_month"].get("month") == end.strftime("%Y-%m"), "上月数据的月份与统计区间一致",
       "last_month.month 为 %r，应为 %s" % (p["last_month"].get("month"), end.strftime("%Y-%m")))

    c = p["competition"]
    series = c.get("series") or []
    ck(5, len(series) == calendar.monthrange(y, m)[1] and c.get("observation_days") == 15,
       "抵达日序列覆盖整个上月，观测天数为 15",
       "series 有 %d 项（应为 %d 项），observation_days=%r" % (len(series), calendar.monthrange(y, m)[1], c.get("observation_days")))
    ck(5, any(k.startswith("competitor_") for k in (series[0] if series else {})), "包含竞争酒店的平均价格",
       "series 中没有竞争酒店的平均价格字段")

    cy = p["cycle_features"]
    keys = [k for k in cy if k.startswith("dba") and k.endswith("_share")]
    ck(6, all(k in cy for k in ("weekday_vs_weekend", "holiday_vs_normal")) and keys,
       "周期特征三组数据齐全", "周期特征缺少：weekday_vs_weekend、holiday_vs_normal 或 DBA 占比")
    for k in keys:
        for g, v in (cy[k] or {}).items():
            if isinstance(v, (int, float)):
                ck(6, 0 <= v <= 1, "DBA 占比在 0 至 1 之间", "%s.%s = %r，应在 0 至 1 之间" % (k, g, v))
    ck(7, not is_empty(p.get("conclusions")) if require_conclusions else True,
       "已包含结论部分", "缺少结论部分 conclusions")
    if require_conclusions and not is_empty(p.get("conclusions")):
        con = p["conclusions"]
        for name in CONCLUSIONS:
            item = con.get(name) or {}
            ev = item.get("evidence") or []
            weak = [e for e in ev if not re.search(r"\d", str(e))]
            ck(7, not is_empty(item.get("text")) and len(ev) >= 2 and not weak,
               "结论 %s 有文字和至少两条含数值的依据" % name,
               "结论 %s 需要文字说明和至少两条含数值的依据，当前依据 %d 条" % (name, len(ev)))
    ck(8, True, "缺失字段：%s" % ("无" if not p.get("missing_fields") else "、".join(p["missing_fields"])), "")
    passed = all(ok for _, ok, _ in res)
    return res, passed


def main():
    ap = argparse.ArgumentParser(description="酒店经营画像校验")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--require-conclusions", action="store_true")
    a = ap.parse_args()
    try:
        text = open(a.profile, encoding="utf-8").read().strip()
        m = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
        p = json.loads(m.group(1) if m else text[text.find("{"):])
    except Exception as e:
        print("无法解析输入：%s" % e)
        sys.exit(2)
    res, passed = validate(p, a.require_conclusions)
    for no, ok, note in res:
        print("%s 第 %d 项  %s" % ("PASS" if ok else "FAIL", no, note))
    fails = [x for x in res if not x[1]]
    print("\n共 %d 项，不通过 %d 项" % (len(res), len(fails)))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
