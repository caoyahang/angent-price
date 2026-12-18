#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成模拟数据包，用于案例和自测。数据由固定随机种子生成，不代表任何真实酒店。

用法：python3 make_sample_input.py --output 数据包.json
"""
import argparse
import json
import random
from datetime import date, timedelta

random.seed(20261201)
HOTEL = "DEMO-001"
ROOMS = 200
UPDATED = date(2026, 12, 1)


def months(n=12):
    out = []
    y, m = 2025, 12
    for _ in range(n):
        import calendar
        days = calendar.monthrange(y, m)[1]
        # 夏季和 12 月为旺季
        season = {"2026-06": 0.86, "2026-07": 0.90, "2026-08": 0.88, "2026-09": 0.84,
                  "2025-12": 0.83, "2026-01": 0.62, "2026-02": 0.58, "2026-03": 0.64}.get("%04d-%02d" % (y, m), 0.72)
        sold = int(ROOMS * days * season)
        adr = 360 + (season - 0.72) * 500
        rev = round(sold * adr)
        segs = [("协议公司", "协议组", 0.48), ("线下散客", "散客组", 0.10),
                ("线上散客", "散客组", 0.30), ("团队", "团队组", 0.12)]
        out.append({"month": "%04d-%02d" % (y, m), "days": days,
                    "sellable_room_nights": ROOMS * days, "rooms_sold": sold, "room_revenue": rev,
                    "segments": [{"segment": s, "group": g, "revenue": round(rev * sh)} for s, g, sh in segs]})
        m = m + 1 if m < 12 else 1
        if m == 1:
            y += 1
    return out


def prices():
    """2026-10-15 至 2026-11-30 的每日线上散客价格。"""
    out = {"own": {}, "C01": {}, "C02": {}}
    d = date(2026, 10, 15)
    while d <= date(2026, 11, 30):
        t = (d - date(2026, 10, 15)).days / 47.0
        out["own"][d.isoformat()] = round(300 + 12 * t + random.uniform(-8, 8))
        out["C01"][d.isoformat()] = round(320 - 10 * t + random.uniform(-8, 8))
        out["C02"][d.isoformat()] = round(270 + 5 * t + random.uniform(-6, 6))
        if random.random() < 0.03:
            del out["C02"][d.isoformat()]
        d += timedelta(days=1)
    return out


def daily_stays(holidays):
    out = []
    d = date(2025, 12, 1)
    while d <= date(2026, 11, 30):
        import calendar
        wd = d.weekday()
        season = {"2026-06": 0.86, "2026-07": 0.90, "2026-08": 0.88, "2026-09": 0.84,
                  "2025-12": 0.83, "2026-01": 0.62, "2026-02": 0.58, "2026-03": 0.64}.get("%04d-%02d" % (d.year, d.month), 0.72)
        occ = season + (0.10 if wd >= 4 else -0.03) + (0.12 if d.isoformat() in holidays else 0) + random.uniform(-0.05, 0.05)
        sold = int(ROOMS * occ)
        online = int(ROOMS * 0.18 * (1.3 if wd >= 4 else 0.9))
        out.append({"date": d.isoformat(), "rooms_sold": sold, "sellable_rooms": ROOMS,
                    "online_roomnights": online,
                    "online_roomnights_dba_le3": int(online * (0.62 if wd >= 4 else 0.41))})
        d += timedelta(days=1)
    return out


HOLIDAYS = []
for a, b in [("2026-01-01", "2026-01-03"), ("2026-02-15", "2026-02-21"), ("2026-04-04", "2026-04-06"),
             ("2026-05-01", "2026-05-05"), ("2026-06-19", "2026-06-21"), ("2026-09-25", "2026-09-27"),
             ("2026-10-01", "2026-10-07")]:
    d = date.fromisoformat(a)
    while d <= date.fromisoformat(b):
        HOLIDAYS.append(d.isoformat())
        d += timedelta(days=1)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    a = ap.parse_args()
    json.dump({"hotel_id": HOTEL, "room_count": ROOMS, "opening_date": "2019-03-01",
               "updated_date": UPDATED.isoformat(), "months": months(), "prices": prices(),
               "daily_stays": daily_stays(HOLIDAYS), "holidays": HOLIDAYS},
              open(a.output, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("已生成模拟数据包：", a.output)
