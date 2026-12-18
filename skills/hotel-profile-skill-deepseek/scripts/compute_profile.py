#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""酒店经营画像：数据部分的计算程序。

画像的数据部分由本程序计算，结论部分由 AI 依据主提示词撰写。
本程序不做数据库访问，输入是由系统从数据库取出的标准数据包。

用法：
    python3 compute_profile.py --input 数据包.json --output 画像数据.json [--params 参数表.json]

输入数据包的字段见《规则文件 02：数据与计算》。
"""
import argparse
import calendar
import json
import sys
from collections import defaultdict
from datetime import date, timedelta

DEFAULT_PARAMS = {
    "annual_months": 12,          # 滚动的月数
    "observation_days": 15,       # 抵达日前的观测天数
    "min_observations": 10,       # 观测日不足此数时，该抵达日的平均价格记为 null
    "dba_days": 3,                # 只统计抵达日前几天内的预定量
    "weekday_group": {            # 星期分组：0 为周一
        "mon_thu": [0, 1, 2, 3],
        "fri_sun": [4, 5, 6],
    },
    "season_high_pct": 0.10,      # 月入住率高于 12 个月均值的比例，视为旺季月份
    "season_low_pct": 0.10,       # 月入住率低于 12 个月均值的比例，视为淡季月份
    "round_digits": 4,
}


def r(x, d):
    return None if x is None else round(x, d)


def prev_month_first(updated):
    """更新日所在月的上一个自然月。"""
    d = date.fromisoformat(str(updated)[:10])
    y, m = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return y, m


def main():
    ap = argparse.ArgumentParser(description="酒店经营画像数据计算")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--params", help="参数表 JSON，缺省用内置默认值")
    a = ap.parse_args()
    data = json.load(open(a.input, encoding="utf-8"))
    P = dict(DEFAULT_PARAMS)
    if a.params:
        P.update(json.load(open(a.params, encoding="utf-8")))
    rd = P["round_digits"]

    upd = date.fromisoformat(str(data["updated_date"])[:10])
    y, m = prev_month_first(upd)
    # 上月所在的月份 keyed "YYYY-MM"
    last_key = "%04d-%02d" % (y, m)

    # ---------- 基本信息 ----------
    months_all = sorted(data.get("months") or [], key=lambda x: x["month"])
    if months_all:
        while months_all and months_all[-1]["month"] > last_key:
            months_all.pop()
    months = months_all[-P["annual_months"]:]
    if not months:
        print("数据包中没有可用的月度数据")
        sys.exit(2)

    # ---------- 年度经营（滚动 12 个月） ----------
    monthly = []
    seg_total = defaultdict(float)
    total_revenue = 0.0
    for mo in months:
        sold, sellable, rev = mo["rooms_sold"], mo["sellable_room_nights"], mo["room_revenue"]
        monthly.append({
            "month": mo["month"],
            "rooms_sold": sold,
            "occupancy": r(sold / sellable, rd) if sellable else None,
            "room_revenue": r(rev, 2),
            "adr": r(rev / sold, 2) if sold else None,
            "revpar": r(rev / sellable, 2) if sellable else None,
        })
        total_revenue += rev
        for s in mo.get("segments") or []:
            seg_total[(s["segment"], s.get("group", ""))] += s["revenue"]
    segments = [{"segment": k[0], "group": k[1], "revenue": r(v, 2),
                 "share": r(v / total_revenue, rd) if total_revenue else None}
                for k, v in sorted(seg_total.items(), key=lambda kv: -kv[1])]

    # ---------- 上月经营 ----------
    lm = months[-1]
    lm_rev_total = sum(s["revenue"] for s in lm.get("segments") or [])
    last_month = {
        "month": lm["month"],
        "rooms_sold": lm["rooms_sold"],
        "occupancy": r(lm["rooms_sold"] / lm["sellable_room_nights"], rd) if lm["sellable_room_nights"] else None,
        "room_revenue": r(lm["room_revenue"], 2),
        "adr": r(lm["room_revenue"] / lm["rooms_sold"], 2) if lm["rooms_sold"] else None,
        "revpar": r(lm["room_revenue"] / lm["sellable_room_nights"], 2) if lm["sellable_room_nights"] else None,
        "segments": [{"segment": s["segment"], "group": s.get("group", ""), "revenue": r(s["revenue"], 2),
                      "share": r(s["revenue"] / lm_rev_total, rd) if lm_rev_total else None}
                     for s in sorted(lm.get("segments") or [], key=lambda s: -s["revenue"])],
    }

    # ---------- 竞争态势：过去一个月每个抵达日的平均价格 ----------
    prices = data.get("prices") or {}
    ndays = calendar.monthrange(y, m)[1]
    arrival_dates = [date(y, m, d + 1) for d in range(ndays)]
    obs = P["observation_days"]
    series = []
    for d in arrival_dates:
        row = {"arrival_date": d.isoformat()}
        for who, pm in sorted(prices.items()):
            vals = [pm[(d - timedelta(days=k)).isoformat()]
                    for k in range(1, obs + 1)
                    if (d - timedelta(days=k)).isoformat() in pm]
            key = "own_avg_price" if who == "own" else "competitor_%s_avg_price" % who
            row[key] = r(sum(vals) / len(vals), 2) if len(vals) >= P["min_observations"] else None
        series.append(row)
    comp_summary = {}
    for key in series[0]:
        if key == "arrival_date":
            continue
        vals = [(s["arrival_date"], s[key]) for s in series if s[key] is not None]
        if not vals:
            comp_summary[key] = {"mean": None, "n": 0, "trend": None}
            continue
        half = len(vals) // 2
        mean = sum(v for _, v in vals) / len(vals)
        first = sum(v for _, v in vals[:half]) / half if half else mean
        second = sum(v for _, v in vals[half:]) / (len(vals) - half)
        comp_summary[key] = {
            "mean": r(mean, 2),
            "n": len(vals),
            "first_half_mean": r(first, 2),
            "second_half_mean": r(second, 2),
            "trend": "上升" if second > first else ("下降" if second < first else "持平"),
        }
    own_mean = (comp_summary.get("own_avg_price") or {}).get("mean")
    gaps = {}
    for key, s in comp_summary.items():
        if key.startswith("competitor_") and own_mean is not None and s["mean"] is not None:
            gaps[key + "_gap"] = r(own_mean - s["mean"], 2)
    competition = {
        "arrival_month": last_key,
        "observation_days": obs,
        "min_observations": P["min_observations"],
        "series": series,
        "summary": comp_summary,
        "own_minus_competitor": gaps,
    }

    # ---------- 周期特征（滚动 12 个月） ----------
    start = date.fromisoformat(months[0]["month"] + "-01")
    end = date(y, m, ndays)
    holidays = set(data.get("holidays") or [])
    grp = {"mon_thu": {"sold": 0, "sellable": 0, "dba": 0, "online": 0},
           "fri_sun": {"sold": 0, "sellable": 0, "dba": 0, "online": 0},
           "holiday": {"sold": 0, "sellable": 0}, "normal": {"sold": 0, "sellable": 0}}
    for row in data.get("daily_stays") or []:
        d = date.fromisoformat(str(row["date"])[:10])
        if d < start or d > end:
            continue
        g = "mon_thu" if d.weekday() in P["weekday_group"]["mon_thu"] else "fri_sun"
        for acc in (grp[g], grp["holiday"] if d.isoformat() in holidays else grp["normal"]):
            acc["sold"] += row["rooms_sold"]
            acc["sellable"] += row["sellable_rooms"]
        grp[g]["dba"] += row.get("online_roomnights_dba_le%d" % P["dba_days"], 0)
        grp[g]["online"] += row.get("online_roomnights", 0)
    occ = lambda acc: r(acc["sold"] / acc["sellable"], rd) if acc["sellable"] else None
    share = lambda acc: r(acc["dba"] / acc["online"], rd) if acc["online"] else None
    a_, b_ = occ(grp["mon_thu"]), occ(grp["fri_sun"])
    h_, n_ = occ(grp["holiday"]), occ(grp["normal"])
    cycle = {
        "period": "%s 至 %s" % (start.isoformat(), end.isoformat()),
        "weekday_vs_weekend": {
            "mon_thu_occupancy": a_, "fri_sun_occupancy": b_,
            "fri_sun_minus_mon_thu": r(b_ - a_, rd) if a_ is not None and b_ is not None else None,
        },
        "holiday_vs_normal": {
            "holiday_occupancy": h_, "normal_occupancy": n_, "holiday_days": len(holidays),
            "holiday_minus_normal": r(h_ - n_, rd) if h_ is not None and n_ is not None else None,
        },
        "dba%d_share" % P["dba_days"]: {
            "mon_thu": share(grp["mon_thu"]), "fri_sun": share(grp["fri_sun"]),
            "basis": "实际入住的线上散客间夜",
        },
    }

    # ---------- 年度均値与旺季淡季（供结论使用） ----------
    occs = [x["occupancy"] for x in monthly if x["occupancy"] is not None]
    mean_occ = sum(occs) / len(occs) if occs else None
    high, low = [], []
    if mean_occ is not None:
        for x in monthly:
            if x["occupancy"] is None:
                continue
            if x["occupancy"] >= mean_occ * (1 + P["season_high_pct"]):
                high.append(x["month"])
            elif x["occupancy"] <= mean_occ * (1 - P["season_low_pct"]):
                low.append(x["month"])
    annual = {
        "months": monthly,
        "mean_occupancy": r(mean_occ, rd),
        "mean_revpar": r(sum(x["revpar"] for x in monthly) / len(monthly), 2),
        "season_high_months": high,
        "season_low_months": low,
        "segments": segments,
        "season_rule": "月入住率高于 12 个月均值 %d%% 为旺季月份，低于 %d%% 为淡季月份" % (
            P["season_high_pct"] * 100, P["season_low_pct"] * 100),
    }

    profile = {
        "hotel_id": data.get("hotel_id"),
        "room_count": data.get("room_count"),
        "opening_date": data.get("opening_date"),
        "updated_date": upd.isoformat(),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "months_covered": len(months),
        "annual": annual,
        "last_month": last_month,
        "competition": competition,
        "cycle_features": cycle,
        "conclusions": None,
        "missing_fields": [k for k in ("room_count", "prices", "daily_stays", "holidays") if not data.get(k)],
    }
    json.dump(profile, open(a.output, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("已生成画像数据：%s（%d 个月，%d 个抵达日）" % (a.output, len(months), len(series)))


if __name__ == "__main__":
    main()
