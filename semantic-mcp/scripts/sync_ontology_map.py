"""Refresh the offline graph from the installed ontology and retain reviewed cases."""
import argparse
import csv
import json
import re
from pathlib import Path

from sqlalchemy import create_engine
from revmoment_ontology import load_ontology, list_ontology

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--docs-dir", type=Path, default=Path(__file__).resolve().parents[3] / "docs",
                    help="含原始地图和两份 CSV 的项目资料目录")
docs = parser.parse_args().docs_dir.resolve()
for name in ("本体地图.html", "本体地图.csv", "能力与验收.csv"):
    if not (docs / name).is_file():
        parser.error(f"缺少 {docs / name}，请用 --docs-dir 指定项目资料目录。")
page = docs / "本体地图.html"
html = page.read_text()
block = re.search(r'<script id="model" type="application/json">(.*?)</script>', html)
model = json.loads(block[1])
ontology = load_ontology()
model["version"] = ontology.version
nodes = {node["id"]: node for node in model["nodes"]}
edges = {edge["id"]: edge for edge in model["edges"]}
engine = create_engine("postgresql+psycopg://")
catalog = {m["id"]: m for m in list_ontology(ontology, engine).matches}
engine.dispose()
groups = {
    "inventory": "room_type inventory_snapshot price_policy sellable_inventory inventory hotel_inventory",
    "pricing": "price_observation channel effective_price tier_config competitor_directory command",
    "demand": "forecast_snapshot sales_target transient offline_otb group_otb historical_transient_mean model_forecast_rooms empirical_forecast_rooms segment_budget",
}
group_of = {i: group for group, keys in groups.items() for i in keys.split()}
examples = {
    "forecast_snapshot": "forecast_observation", "price_observation": "effective_rate_observation",
    "inventory_snapshot": "sellable_room_inventory", "market_segment": "segment_tree",
    "price_policy": "price_limit", "historical_transient_mean": "transient_otb_pace",
    "model_forecast_rooms": "forecast_observation", "empirical_forecast_rooms": "forecast_observation",
}
evidence = {
    "hotel_otb": "全店汇总 123 间，独立读取全店行。",
    "online_otb": "线上 55 间。与单项在手查询共用市场树和汇总规则。",
    "offline_otb": "线下散客 57 间。", "group_otb": "团队 11 间，散客 Pace 排除团队。",
    "historical_transient_mean": "16 个完整历史日，均值 145.125 间。",
    "transient_otb_pace": "（55＋57）÷145.125 ≈ 77.17%。仅供留存档对账。",
    "model_forecast_rooms": "142 间。更新晚于请求档，不能作为当时已知预测。",
    "empirical_forecast_rooms": "原值 142.5 间，显示 143 间。",
    "room_balance": "220−121＝99 间，配置外 DE 2 间，实际可售待核。",
    "effective_price": "本店挂牌 1051，原币缺失。未取得渠道生效回执。",
    "price_policy": "当前线下阶梯与预测入住率条件分别核对，历史动作留空。",
    "sales_target": "当日未查到预算行，预算间夜不可替代线上目标。",
    "quote_observation": "已读原始抓取及当前分层，产品条款、原币、可订和首见不全，实库锚价留空。",
}
kinds = dict(entity="实体", metric="指标", concept="概念")
for item in [*ontology.entities, *ontology.metrics, *ontology.concepts]:
    key = item.id
    node = nodes.setdefault(key, dict(id=key, group=group_of.get(key, "core"),
                                      cases=nodes.get(examples.get(key), {}).get("cases", []), evidence=""))
    node.update(label=item.name, kind=kinds[ontology.kind_of(item)], definition=item.definition,
                status="待专家确认" if item.status == "draft" else "已确认",
                fields=getattr(item, "attributes", {}), hints=[])
    if key in catalog:
        tools = [route["tool"] for route in catalog[key]["routes"]]
        node["hints"] = ["实库入口 · " + (" / ".join(tools) or "暂无直接指标查询"),
                         "单位 · " + item.unit, item.as_of_rule, *item.edge_cases]
    if key in evidence:
        node["hints"].insert(0, "酒店 35 · 12-12 抵达 · 12-10 13 时档 · " + evidence[key])

for source in ontology.sources.tables:
    key = "source:" + source.id
    node = nodes.setdefault(key, dict(id=key, label=source.table.split(".")[-1],
                                      group=group_of.get(source.id, "core"), cases=[]))
    node.update(kind="数据源", definition=source.visibility, evidence=source.table,
                status="样本" if source.id.startswith("demo_") else "已登记",
                fields={}, hints=["字段 · " + "、".join(source.columns), "来源核实状态 · " + source.status])


def connect(key, start, end, label, kind, definition, pending=False):
    assert start in nodes and end in nodes, (start, end)
    edges[key] = dict(id=key, source=start, target=end, label=label, kind=kind,
                      definition=definition, pending=pending)


for r in ontology.relations:
    connect(r.id, r.from_, r.to, r.name, "本体关系", r.definition, r.status == "draft")
for m in ontology.metrics:
    for kind, inputs in [("计算依赖", m.inputs), ("统计粒度", m.grain),
                         ("数据来源", ["source:" + s for s in m.sources])]:
        for key in inputs:
            if not any(e["source"] == key and e["target"] == m.id and e["kind"] == kind for e in edges.values()):
                connect(f"{kind}:{key}:{m.id}", key, m.id, kind, kind, m.definition)
links = {"command": "price_observation", "tier_config": "quote_observation",
         "competitor_directory": "quote_observation", "posted_price": "price_observation",
         "inventory": "inventory_snapshot", "hotel_inventory": "inventory_snapshot",
         "segment_budget": "sales_target", "walkin_limits": "price_policy", "segment_tree": "market_segment"}
for source, target in links.items():
    connect("evidence:" + source, "source:" + source, target, "对账依据", "数据来源",
            ontology.sources.table(source).visibility, True)
for key, case in examples.items():
    connect("case:" + key, key, case, "关联案例", "案例或代码依据", nodes[case]["definition"], True)
for key, target in [("transient", "transient_otb_pace"), ("effective_price", "price_observation"),
                    ("sellable_inventory", "inventory_snapshot")]:
    connect("scope:" + key, target, key, "口径核对", "案例或代码依据", nodes[key]["definition"], True)
for start, end in [("breakeven_volume_lift", "contribution_breakeven"), ("channel", "channel_adr"),
                   ("room_type", "upgrade_revenue"), ("decision", "pricing_review_trigger")]:
    connect("review:" + end, start, end, "待核业务关联", "案例或代码依据", nodes[end]["definition"], True)
model.update(nodes=list(nodes.values()), edges=list(edges.values()))
assert all(e["source"] in nodes and e["target"] in nodes for e in edges.values())
assert all(n["group"] in model["groups"] for n in nodes.values())
payload = json.dumps(model, ensure_ascii=False).replace("<", r"\u003c")
page.write_text(html[:block.start(1)] + payload + html[block.end(1):])
print(ontology.version, len(nodes), len(edges))

path = docs / "本体地图.csv"
with path.open(encoding="utf-8-sig", newline="") as f:
    rows = list(csv.reader(f))
rows[0][1] = "本体 " + ontology.version
register = {row[0]: row for row in rows[8:]}
with (docs / "能力与验收.csv").open(encoding="utf-8-sig", newline="") as f:
    questions = [r for r in csv.reader(f) if r[0].startswith("BQ-")]
register["segment_tree"][6] = ontology.version
for item in ontology.items():
    key = item.id
    kind = kinds.get(ontology.kind_of(item), "关系" if item in ontology.relations else "影响假设")
    row = register.setdefault(key, [key, kind, item.definition, "待专家确认", "", "", ""])
    row[6] = ontology.version
    ids = [r[0] for r in questions if key in re.split("[,、]", r[15])]
    if ids:
        row[4] = "、".join(ids)
    if key in catalog and catalog[key]["routes"]:
        row[3] = "实库入口 " + " / ".join(r["tool"] for r in catalog[key]["routes"]) + "，专家待确认"
    if key in evidence:
        row[5] = row[5].split("【本次对账】")[0] + "【本次对账】" + evidence[key]
for source in ontology.sources.tables:
    key = "source:" + source.id
    register[key] = [key, "数据源", source.table, source.status, "", source.visibility, ontology.version]
with path.open("w", encoding="utf-8-sig", newline="") as f:
    csv.writer(f).writerows([*rows[:8], *register.values()])
