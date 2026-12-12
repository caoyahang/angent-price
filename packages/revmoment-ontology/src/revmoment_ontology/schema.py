"""语义库 revmoment_semantic 的表结构（SQLAlchemy Core，不用 ORM）。

语义库内部时间存 UTC。测试用 SQLite 建同样的表。
"""

from sqlalchemy import (
    Boolean, Column, Date, DateTime, Index, Integer, MetaData, Numeric, String, Table, Text,
)

TS = DateTime()

metadata = MetaData()

hotel = Table(
    "hotel", metadata,
    Column("hotel_id", Integer, primary_key=True, autoincrement=False),
    Column("name", String(128), nullable=False),
    Column("timezone", String(64), nullable=False),
    comment="酒店（本店和竞对）",
)

rate_product = Table(
    "rate_product", metadata,
    Column("product_id", String(64), primary_key=True),
    Column("hotel_id", Integer, nullable=False, index=True),
    Column("room_type", String(64), nullable=False),
    Column("channel", String(32), nullable=False),
    Column("meal", String(32), nullable=False),
    Column("cancel_policy", String(32), nullable=False),
    Column("tax_included", Boolean, nullable=False),
    Column("occupancy", Integer, nullable=False),
    comment="房价产品：房型、渠道、餐食、退改、含税、入住人数都相同才算同一产品",
)

hotel_competitor = Table(
    "hotel_competitor", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("subject_hotel_id", Integer, nullable=False),
    Column("competitor_hotel_id", Integer, nullable=False),
    Column("tier", String(16), nullable=False, comment="high / low"),
    Column("valid_from", TS, nullable=False),
    Column("valid_to", TS, nullable=True),
    Column("recorded_at", TS, nullable=False, comment="登记时间，按当时已登记的版本取"),
    Column("source", String(64), nullable=False),
    Index("ix_competitor_subject_tier", "subject_hotel_id", "tier"),
    comment="竞对关系，带生效期；同一对酒店的有效期不能重叠（写入时由程序检查）",
)

product_comparability = Table(
    "product_comparability", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("subject_product_id", String(64), nullable=False, index=True),
    Column("competitor_product_id", String(64), nullable=False),
    Column("valid_from", TS, nullable=False),
    Column("valid_to", TS, nullable=True),
    Column("recorded_at", TS, nullable=False),
    Column("basis", Text, nullable=True, comment="可比依据，经理确认"),
    comment="可比产品对应，带生效期",
)

quote_observation = Table(
    "quote_observation", metadata,
    Column("quote_id", String(64), primary_key=True),
    Column("product_id", String(64), nullable=False),
    Column("stay_date", Date, nullable=False),
    Column("price", Numeric(10, 2), nullable=False),
    Column("currency", String(3), nullable=False),
    Column("bookable", Boolean, nullable=False),
    Column("observed_at", TS, nullable=False, comment="抓取时间"),
    Column("available_at", TS, nullable=False, comment="系统可见时间"),
    Column("source", String(64), nullable=False),
    Column("batch_id", String(64), nullable=True),
    Index("ix_quote_product_stay_available", "product_id", "stay_date", "available_at"),
    comment="竞对和本店的报价观测，只追加",
)
