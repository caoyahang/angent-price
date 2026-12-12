"""Market scope, branch subtotals and reconciliation against the reviewed hotel ledger."""

def branch_markets(code, nodes, children):
    if not children[code]:
        return set(nodes[code].market_codes)
    return set().union(*(branch_markets(child, nodes, children) for child in children[code]))


def descendants(code, children):
    yield code
    for child in children[code]:
        yield from descendants(child, children)


def market_subtotal(code, nodes, children, rooms, total_market):
    markets = sorted(branch_markets(code, nodes, children) - {total_market})
    missing = [market for market in markets if market not in rooms]
    unmapped = any(not children[node] and not nodes[node].market_codes
                   for node in descendants(code, children))
    subtotal = None if missing or unmapped else sum(rooms[market] for market in markets)
    return markets, missing, subtotal


def apply_ledger(sources, hotel_id, scope, nodes, children, branches, value, flags, notes, rooms, total_market):
    record = next((r for r in sources.reconciliations
                   if (r.hotel_id, r.metric) == (hotel_id, "online_otb")), None)
    if record is None or set(scope) != set(record.market_set):
        flags.append("mapping_not_reconciled")
        if record is None:
            notes.append("该酒店的市场口径尚无对账记录。")
        else:
            added = "、".join(sorted(set(scope) - set(record.market_set))) or "无"
            removed = "、".join(sorted(set(record.market_set) - set(scope))) or "无"
            notes.append(f"当前市场集合与对账记录不同，新增 {added}，减少 {removed}。")
    for issue in sources.open_issues:
        if (issue.hotel_id, issue.metric) != (hotel_id, "online_otb"):
            continue
        if issue.status != "open" or issue.node not in nodes:
            continue
        if "segment_membership_disputed" not in flags:
            flags.append("segment_membership_disputed")
        for branch in branches:
            if issue.node in descendants(branch["code"], children):
                branch["disputed"] = True
                branch["issue_ids"].append(issue.id)
        code = issue.node
        name = nodes[code].name
        label = f"{code} 分支" if code == name else f"{code}（{name}）"
        _, _, subtotal = market_subtotal(code, nodes, children, rooms, total_market)
        description = f"{issue.question}，待{issue.owner}确认。"
        if value is None:
            reason = "因缺市场行" if "segment_market_data_missing" in flags else ""
            inclusion = f"本次{reason}未出合计，分市场口径另有争议"
            if subtotal is None:
                inclusion += f"。{label}有缺项未计小计"
        else:
            count = f" {subtotal} 间" if subtotal is not None else "，该节点有缺项未计小计"
            inclusion = f"当前合计含 {label}{count}"
        notes.append(f"{inclusion}。{description}")
