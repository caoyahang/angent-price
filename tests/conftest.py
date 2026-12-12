"""测试用 SQLite 内存库和演示数据。数据是虚构的，只用来检查取数规则。

场景：本店 35 的公开价产品 P35-STD，抵达日 2026-12-12，决策日 2026-12-05（北京时间）。
- 竞对 A、B 为高阶；C 为低阶；D 为高阶但 12-06 才生效；E 为高阶但没有可比产品。
- A 另有一个不可退产品，价格更低，但不可比。
- B 在 10:50 抓到的报价 11:20 才进系统（报价晚到）。
- A 在 11:10 的最新观测为不可订。
"""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from revmoment_ontology import schema
from revmoment_ontology import load_ontology


def bj(s: str) -> datetime:
    """北京时间字符串转 UTC（库里存 UTC）。"""
    return datetime.fromisoformat(s) - timedelta(hours=8)


@pytest.fixture(scope="session")
def ontology():
    return load_ontology()


def add_hotel_directory(conn):
    conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
    conn.exec_driver_sql("""
        CREATE TABLE public.hotel_basic_config (
            hotel_id INTEGER PRIMARY KEY, hotel_name TEXT NOT NULL, city_name TEXT,
            is_active BOOLEAN NOT NULL, total_rooms INTEGER
        )
    """)
    conn.exec_driver_sql("INSERT INTO public.hotel_basic_config VALUES (?, ?, ?, ?, ?)", [
        (35, "北京泛太平洋酒店", "北京", True, 220),
        (9001, "上海泛太平洋酒店", "上海", True, 100),
        (9002, "停用示例酒店", None, False, 100),
    ])


@pytest.fixture
def hotel_directory_engine():
    eng = create_engine("sqlite://", poolclass=StaticPool,
                        connect_args={"check_same_thread": False})
    with eng.begin() as conn:
        add_hotel_directory(conn)
    yield eng
    eng.dispose()


def make_demo_engine():
    """建一个装好演示数据的 SQLite 内存库。测试和演示共用。"""
    eng = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool,
                        connect_args={"check_same_thread": False})
    schema.metadata.create_all(eng)
    with eng.begin() as conn:
        add_hotel_directory(conn)
        conn.execute(schema.hotel.insert(), [
            {"hotel_id": 35, "name": "本店", "timezone": "Asia/Shanghai"},
            {"hotel_id": 101, "name": "竞对A", "timezone": "Asia/Shanghai"},
            {"hotel_id": 102, "name": "竞对B", "timezone": "Asia/Shanghai"},
            {"hotel_id": 103, "name": "竞对C", "timezone": "Asia/Shanghai"},
            {"hotel_id": 104, "name": "竞对D", "timezone": "Asia/Shanghai"},
            {"hotel_id": 105, "name": "竞对E", "timezone": "Asia/Shanghai"},
        ])
        std = {"room_type": "标准大床", "channel": "OTA", "meal": "无早",
               "cancel_policy": "免费取消", "tax_included": True, "occupancy": 2}
        conn.execute(schema.rate_product.insert(), [
            {"product_id": "P35-STD", "hotel_id": 35, **std},
            {"product_id": "P101-STD", "hotel_id": 101, **std},
            {"product_id": "P101-NR", "hotel_id": 101, **{**std, "cancel_policy": "不可取消"}},
            {"product_id": "P102-STD", "hotel_id": 102, **std},
            {"product_id": "P103-STD", "hotel_id": 103, **std},
            {"product_id": "P104-STD", "hotel_id": 104, **std},
            {"product_id": "P105-STE", "hotel_id": 105, **{**std, "room_type": "套房"}},
        ])
        since = bj("2026-11-01 00:00:00")
        conn.execute(schema.hotel_competitor.insert(), [
            {"subject_hotel_id": 35, "competitor_hotel_id": 101, "tier": "high",
             "valid_from": since, "valid_to": None, "recorded_at": since, "source": "经理确认"},
            {"subject_hotel_id": 35, "competitor_hotel_id": 102, "tier": "high",
             "valid_from": since, "valid_to": None, "recorded_at": since, "source": "经理确认"},
            {"subject_hotel_id": 35, "competitor_hotel_id": 103, "tier": "low",
             "valid_from": since, "valid_to": None, "recorded_at": since, "source": "经理确认"},
            {"subject_hotel_id": 35, "competitor_hotel_id": 104, "tier": "high",
             "valid_from": bj("2026-12-06 00:00:00"), "valid_to": None,
             "recorded_at": bj("2026-12-06 00:00:00"), "source": "经理确认"},
            {"subject_hotel_id": 35, "competitor_hotel_id": 105, "tier": "high",
             "valid_from": since, "valid_to": None, "recorded_at": since, "source": "经理确认"},
        ])
        conn.execute(schema.product_comparability.insert(), [
            {"subject_product_id": "P35-STD", "competitor_product_id": p,
             "valid_from": since, "valid_to": None, "recorded_at": since, "basis": "同档标准间"}
            for p in ("P101-STD", "P102-STD", "P103-STD", "P104-STD")
        ])
        stay = date(2026, 12, 12)

        def q(qid, product, obs, avail, price, bookable=True, stay_date=stay):
            return {"quote_id": qid, "product_id": product, "stay_date": stay_date,
                    "price": price, "currency": "CNY", "bookable": bookable,
                    "observed_at": bj(f"2026-12-05 {obs}:00"),
                    "available_at": bj(f"2026-12-05 {avail}:00"),
                    "source": "竞对抓取", "batch_id": None}

        conn.execute(schema.quote_observation.insert(), [
            q("q1", "P101-STD", "09:00", "09:02", 1218),
            q("q2", "P101-STD", "10:30", "10:32", 1180),
            q("q3", "P101-STD", "11:10", "11:12", 1180, bookable=False),
            q("q4", "P101-NR", "10:00", "10:02", 990),
            q("q5", "P102-STD", "09:30", "09:32", 1260),
            q("q6", "P102-STD", "10:50", "11:20", 1150),
            q("q7", "P103-STD", "09:00", "09:01", 838),
            q("q8", "P104-STD", "09:00", "09:01", 900),
            q("q9", "P102-STD", "09:00", "09:01", 700, stay_date=date(2026, 12, 13)),
        ])
    return eng


@pytest.fixture()
def engine():
    eng = make_demo_engine()
    yield eng
    eng.dispose()


@pytest.fixture
def sample_engine():
    from semantic_mcp.samples import load_sample_engine

    eng = load_sample_engine()
    yield eng
    eng.dispose()
