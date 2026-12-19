import asyncio
import json
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager

import httpx2
import pytest
import uvicorn
from conftest import ROOT, creation, who
from decision_service.api import application
from decision_service.client import Decision, client, demo, offline_input
from semantic_mcp.connection import business_engine, local_database_url
from semantic_mcp.decision import ClientAuth, Connection
from semantic_mcp.samples import load_sample_engine
from semantic_mcp.server import build_server, load_ontology


@contextmanager
def serve(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        t.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.01)
            assert server.started
            yield port
        finally:
            server.should_exit = True
            t.join(5)


@pytest.mark.parametrize(
    "env,mode",
    [
        ("synthetic", "reconciliation"),
        ("synthetic", "live"),
        ("business", "reconciliation"),
        ("business", "live"),
    ],
)
def test_loopback(tmp_path, env, mode):
    syn = env == "synthetic"
    if not syn and not os.getenv("DECISION_TEST_BUSINESS"):
        pytest.skip("requires authorized read-only business connection")
    p = who(mode, env=env)
    restricted = secrets.token_hex(32)
    offline = secrets.token_hex(32)
    ordinary = secrets.token_hex(32)
    combined = not syn and mode == "live"
    a, b, c = [secrets.token_hex(32) for _ in range(3)]
    engine = (
        load_sample_engine() if syn else business_engine(local_database_url(ROOT / "semantic-mcp/.screct"))
    )

    async def run(port, query):
        async with client(port, restricted) as blind:
            assert len((await blind.list_tools()).tools) == 4
        async with client(port, a) as ds, client(query, c) as m:
            assert len((await ds.list_tools()).tools) == 7
            names = {t.name for t in (await m.list_tools()).tools}
            assert ("get_entity" in names) == combined
            if combined:
                assert "training_inputs" not in names
                normal = {"hotel_id": 35, "stay_date": "2026-12-12", "observation": {"kind": "latest"}}
                day = normal["stay_date"]
                single = {"hotel_id": 35, "stay_date": day}
                period = {"hotel_id": 35, "start_date": day, "end_date": day}
                extra = {
                    "query_operating_actuals": period,
                    "query_monthly_overview": {"hotel_id": 35, "month": "2026-12"},
                    "query_last_year_same_period": {"hotel_id": 35, "target_date": day},
                    "query_posted_prices": single,
                    "query_strategy_dashboard": single | {"anchor_date": "2026-12-10"},
                    "query_pricing_decision": single | {"anchor_date": "2026-12-10"},
                    "query_revenue_moments": {"hotel_id": 35, "arrival_date": day},
                    "query_traffic": {"hotel_id": 35, "target_date": day},
                    "query_team_orders": period | {"limit": 1},
                }
                assert names == set(extra) | {
                    "get_entity", "list_ontology", "describe", "query_otb", "query_net_pickup",
                    "query_stay_evidence", "get_metric", "configured_room_count", "breakeven_volume_lift",
                }
                for name, args in [
                    *extra.items(),
                    ("get_entity", {"entity_type": "hotel", "query": "35"}),
                    ("describe", {"concept": "hotel"}),
                    ("list_ontology", {}),
                    ("query_otb", normal),
                ]:
                    r = await m.call_tool(name, args)
                    assert not r.is_error, name
                    cid = r.structured_content["call_id"]
                    assert r.structured_content["decision_id"] is None
                    logs = await ds.call_tool("list_query_logs", {"filters": {"call_id": cid}})
                    assert logs.structured_content["items"][0]["tool"] == name
            assert not (await m.list_resources()).resources
            if mode == "live" and syn:
                sealed = await demo(ds, m)
                assert sealed["body"]["selected_price"] == "999.00"
                assert not sealed["body"]["eligible_for_platform_check"]
                return
            req = creation(p, stay_date="2026-12-12", decision_as_of="2026-12-10T14:00:00+08:00").model_dump(
                mode="json"
            )
            result = await ds.call_tool("create_decision", {"payload": req})
            assert not result.is_error, result.content
            did = result.structured_content["decision_id"]
            ref = {"decision_id": did}
            args = dict(**ref, hotel_id=35, stay_date="2026-12-12")
            slot = {"kind": "capture_slot", "capture_date": "2026-12-10", "capture_hour": 13}
            if mode == "live":
                assert (await m.call_tool("query_otb", normal)).is_error
                for name, params in extra.items():
                    omitted = await m.call_tool(name, params)
                    assert omitted.is_error and "decision_id_required" in omitted.content[0].text
                    forbidden = await m.call_tool(name, params | ref)
                    assert forbidden.is_error and "ordinary_only" in forbidden.content[0].text
                d = Decision(ds, did, m)
                calc = await d.query("breakeven_volume_lift", current_price=100, candidate_price=80)
                assert calc["visible"]["value"] == 0.25
                assert calc["evidence_refs"][0]["purpose"] == "revenue_only"
                r = await d.query(
                    "query_stay_evidence", hotel_id=35, stay_date="2026-12-12", observation=slot
                )
                assert r["visible"]["value"] is None and "142" not in json.dumps(r["visible"])
                assert {e["pointer"] for e in r["pricing_refs"]} == {"/anchor", "/effective_price", "/sellable_inventory"}
                assert all(e in r["evidence_refs"] for e in r["pricing_refs"])
                assert "source_checks" not in r["visible"] and "pricing_refs" not in r["visible"]
                scope = dict(hotel_id=35, stay_date=day, observation=slot)
                reused = d.frozen_metric("hotel_otb", call_id=r["call_id"], **scope)
                assert reused["value"] is None and reused["status"]["next_action"]
                assert reused["evidence_refs"][0] in r["evidence_refs"]
                with pytest.raises(ValueError):
                    d.frozen_metric("hotel_otb", call_id=r["call_id"], **normal)
                with pytest.raises(ValueError):
                    d.frozen_metric("hotel_otb", call_id=calc["call_id"], **scope)
                refs = r["evidence_refs"]
                assert len(refs) >= 12 and all(e["purpose"] == "missing" for e in refs)
                payload = {
                    "judgment_type": "缺项",
                    "conclusion": "等待补数",
                    "reason": "产品与首见待核验",
                    "rule_refs": [],
                }
                with pytest.raises(RuntimeError, match="judgment_required"):
                    await d.write("submit_decision", "wait", action="wait", reason="暂缓")
                with pytest.raises(RuntimeError, match="purpose_rejected"):
                    await d.write(
                        "record_judgment",
                        "missing",
                        **payload,
                        evidence_refs=[refs[0], refs[1] | {"purpose": "baseline"}],
                    )
                failed = await ds.call_tool("get_decision", ref)
                assert failed.structured_content["summary"]["call_count"] == 2
                assert not failed.structured_content["evidence"]
                assert failed.structured_content["rejected_writes"][0]["error_code"] == "purpose_rejected"
                j = await d.write("record_judgment", "missing", **payload, evidence_refs=refs)
                assert await d.write("record_judgment", "missing", **payload, evidence_refs=refs) == j
                sealed = await d.write(
                    "submit_decision",
                    "wait",
                    action="wait",
                    reason="缺少产品级证据",
                    judgment_ids=[j["judgment_id"]],
                    review_signal="核实渠道回执后复核",
                    review_at="2026-12-10T15:00:00+08:00",
                    gaps=[
                        {"item": k, "impact": "无法比较净贡献", "owner": "收益经理"}
                        for k in ("执行价", "实际可售")
                    ],
                )
                assert sealed["body"]["status"] == "deferred" and sealed["candidate_id"] is None
                assert not sealed["body"]["eligible_for_platform_check"]
                return
            first = await m.call_tool(
                "query_otb", dict(**args, observation={"kind": "latest"} if syn else slot)
            )
            assert not first.is_error, first.content
            content = first.structured_content
            assert content["visible"]["total_rooms"] == (97 if syn else 123)
            assert (
                await m.call_tool("query_otb", args | {"decision_id": None, "observation": slot})
            ).is_error
            pickup = await m.call_tool(
                "query_net_pickup",
                dict(
                    **args,
                    start_slot={"kind": "capture_slot", "capture_date": "2026-12-05", "capture_hour": 20},
                    end_slot={"kind": "capture_slot", "capture_date": "2026-12-05", "capture_hour": 21},
                ),
            )
            assert not pickup.is_error, pickup.content
            assert pickup.structured_content["visible"]["net_pickup_rooms"] == -2
            if not syn:
                pred = await m.call_tool(
                    "get_metric", dict(**args, metric_id="model_forecast_rooms", observation=slot)
                )
                assert not pred.is_error, pred.content
                assert pred.structured_content["visible"]["value"] == 142
            j = await ds.call_tool(
                "record_judgment",
                dict(
                    **ref,
                    payload={
                        "request_id": "j",
                        "rule_refs": [],
                        "judgment_type": "test",
                        "conclusion": "ok",
                        "reason": "review",
                        "evidence_refs": [
                            {
                                "call_id": content["call_id"],
                                "pointer": "/total_rooms",
                                "purpose": "reconciliation",
                                "role": "support",
                            }
                        ],
                    },
                ),
            )
            assert not j.is_error, j.content
            res = await ds.call_tool(
                "submit_decision",
                dict(**ref, payload={"request_id": "end", "action": "report", "reason": "ok"}),
            )
            assert not res.is_error, res.content
            async with client(port, offline) as replay:
                from uuid import uuid4

                child = await Decision.start(
                    replay,
                    req | {"request_id": str(uuid4()), "mode": "reevaluate", "parent_decision_id": did},
                )
                r = await offline_input(
                    child, offline, "r1", port=port, metric="hotel_otb", purpose="reconciliation"
                )
                assert r["visible"]["value"] == content["visible"]["total_rooms"]
                assert (await replay.call_tool("get_decision", ref)).is_error
                await child.write("submit_decision", "done", action="report", reason="核对完成")
            async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}/v1/", trust_env=False) as http:
                assert (await http.get("decisions")).status_code == 401
                http.headers.update({"Authorization": "Bearer " + a})
                assert (await http.put("internal/calls/" + did + "/finish", json={})).status_code == 401
                archive = (await http.get("decisions/" + did)).json()
                assert archive["result"] == res.structured_content
                assert archive["calls"][0]["versions"]["sql"]
                assert len(archive["calls"]) == (2 if syn else 3)
                assert (await http.post("decisions", json=req)).json()["decision_id"] == did

    try:
        with serve(
            application(
                {
                    ordinary: who("ordinary", "producer", env),
                    offline: who("reevaluate", env=env),
                    restricted: who("blind"),
                    a: p,
                    b: who(p.mode, "producer", env),
                }
            )
        ) as port:
            path = tmp_path / "profile"
            path.write_text(
                json.dumps(
                    {
                        "env": env,
                        "mode": p.mode,
                        "port": port,
                        "service_token": b,
                        "client_token": c,
                        "code": "test",
                    }
                )
            )
            cfg = Connection(path, syn)
            if combined:
                public = tmp_path / "ordinary"
                public.write_text(
                    json.dumps(
                        {
                            "env": "business",
                            "mode": "ordinary",
                            "port": port,
                            "service_token": ordinary,
                            "client_token": secrets.token_hex(32),
                        }
                    )
                )
                cfg.enable_ordinary(public)
            server = build_server(load_ontology(), engine, archive=cfg)
            app = server.streamable_http_app(json_response=True, stateless_http=True)
            app.add_middleware(ClientAuth, token=c)
            with serve(app) as query:
                asyncio.run(run(port, query))
    finally:
        engine.dispose()


def test_unconfirmed_query_never_reexecutes(tmp_path, monkeypatch):
    from conftest import otb
    from mcp.server.mcpserver.exceptions import ToolError
    from revmoment_ontology.decision_policy import digest

    path = tmp_path / "profile"
    path.write_text(
        json.dumps(
            {
                "env": "synthetic",
                "mode": "reconciliation",
                "service_token": secrets.token_hex(32),
                "client_token": secrets.token_hex(32),
                "code": "test",
            }
        )
    )
    conn = Connection(path, True)
    executed = []

    def operation():
        executed.append(1)
        return otb(97)

    def query():
        return conn.invoke("query_otb", None, operation, (), {}, "d")

    def reject(*args):
        raise ConnectionError()

    monkeypatch.setattr(conn, "put", reject)
    with pytest.raises(ToolError, match="archive_unavailable"):
        query()
    assert not executed

    def mismatch(cid, phase, body):
        if phase == "begin":
            return {"status": "running", "mode": "reconciliation"}
        return {"status": "succeeded", "visible_hash": digest(otb(98))}

    monkeypatch.setattr(conn, "put", mismatch)
    with pytest.raises(ToolError, match="query_or_archive_failed"):
        query()
    assert executed == [1]


def test_mcp_offline_only():
    """No semantic server, business engine, or business credentials in this session."""
    from conftest import execute, finish, judge, new, otb, report, start
    from decision_service.client import call

    p = who()
    did = new(p)
    sources = []
    for n in (97, 98):
        source = start(p, did)
        finish(source, otb(n))
        sources.append(source)
    judge(p, did, sources[1][1])
    report(p, did)
    saved = execute(p, "get", did=did)
    assert "replay_receipt" not in saved["summary"]
    profiles = {mode: secrets.token_hex(32) for mode in ("trace", "reevaluate", "review")}

    async def run(port):
        for mode in ("trace", "reevaluate"):
            async with client(port, profiles[mode]) as session:
                names = {t.name for t in (await session.list_tools()).tools}
                assert names == {"create_decision", "record_judgment", "record_candidate",
                                 "submit_decision", "replay_input"}
                payload = creation(who(mode), parent_decision_id=did).model_dump(mode="json")
                child = await Decision.start(session, payload)
                header = [f"父档号（parent_decision_id） {did}", f"子档号（decision_id） {child.did}"]
                lines = []

                def check_receipt(response, source_id):
                    assert response["call_id"] not in {source_id, did, child.did}
                    line = (f"第 {len(lines) + 1} 次 · 本次调用号（call_id） {response['call_id']} "
                            f"→ 原调用号（original_call_id） {source_id}")
                    assert response["replay_receipt"].splitlines() == header + [line]
                    lines.append(line)

                if mode == "trace":
                    for i, src in enumerate(sources):
                        r = await child.write("replay_input", str(i), tool="query_otb",
                                              arguments=src[2].arguments)
                        assert r["original_call_id"] == src[1] and r["visible"]["total_rooms"] == 97 + i
                        assert r["mode"] == "trace" and r["report_only"] and "action=report" in r["submission"]
                        check_receipt(r, src[1])
                else:
                    for key in ("selected", "same-source"):
                        r = await child.write("replay_input", key, metric="hotel_otb",
                                              purpose="reconciliation")
                        check_receipt(r, sources[1][1])
                    assert r["visible"]["value"] == 98 and r["original_call_id"] == sources[1][1]
                    assert r["mode"] == "reevaluate" and r["report_only"] and "submission" not in r
                    await child.write("record_judgment", "checked", judgment_type="复核", conclusion="选用修订值",
                                      reason="同一原始记录", rule_refs=[], evidence_refs=r["evidence_refs"])
                result = await child.write("submit_decision", "done", action="report", reason="核验")
                assert result["replay_receipt"].splitlines() == header + lines
                assert result == await child.write("submit_decision", "done", action="report", reason="核验")
            async with client(port, profiles["review"]) as review:
                assert {t.name for t in (await review.list_tools()).tools} == {
                    "compare_decisions", "get_decision", "list_decisions", "list_query_logs"}
                diff = await call(review, "compare_decisions", parent_decision_id=did, decision_id=child.did)
                record = await call(review, "get_decision", decision_id=child.did)
                assert record["summary"]["replay_receipt"] == result["replay_receipt"]
                assert "replay_receipt" not in record["result"]
                if mode == "trace":
                    assert diff["trace"]["complete"]
                else:
                    assert diff["same_inputs"]
    with serve(application({token: who(mode, "reviewer" if mode == "review" else "agent")
                            for mode, token in profiles.items()})) as port:
        asyncio.run(run(port))
    assert execute(p, "get", did=did) == saved


def test_multi_hotel_workbuddy(isolated, tmp_path, monkeypatch):
    """One archive, two simultaneous semantic MCPs and a private WorkBuddy config."""
    from contextlib import ExitStack
    from dataclasses import replace
    from uuid import uuid4

    import psycopg
    import prepare_local
    import check_mcp
    import workbuddy_business as wb
    from decision_service.api import load_profiles
    from decision_service.client import call
    from local_profiles import hotels
    from sqlalchemy import create_engine
    from workbuddy_offline import activate

    root = tmp_path / "identities"
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers":{}}')
    monkeypatch.setattr(prepare_local, "LOCAL", root)
    monkeypatch.setattr(wb, "LOCAL", root)
    monkeypatch.setattr(wb, "CONFIG", config)
    prepare_local.generate(35, actor="server-pricing")
    prepare_local.generate(38, actor="server-pricing")
    stores = hotels(root)
    profiles = load_profiles(*(h.path / "profiles.json" for h in stores.values()))
    with psycopg.connect(isolated) as db:
        db.execute("""CREATE TABLE public.hotel_basic_config
            (hotel_id integer PRIMARY KEY, hotel_name text, is_active boolean, total_rooms integer)""")
        db.execute("INSERT INTO public.hotel_basic_config VALUES (35,'A',true,100),(38,'B',true,200)")
    engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(isolated))

    async def exercise():
        ids = {}
        for h in stores.values():
            # The Agent only needs its live file. Discovery must not write query logs.
            live = h.path / "client-business-live.json"
            before = config.read_bytes()
            async with client(port, h.credentials("live")["decision"]) as ds:
                assert await check_mcp.check(live, h.id, False) is None
                assert not (await call(ds, "list_query_logs", filters={}))["items"]
                cid = await check_mcp.check(live, h.id, True)
                items = (await call(ds, "list_query_logs", filters={}))["items"]
                assert len(items) == 1 and items[0]["call_id"] == cid
            assert config.read_bytes() == before
            await wb.main(h.id)
            original = config.read_bytes()
            current = json.loads(original)["mcpServers"]
            assert current["revmoment-semantic"]["url"] == f"http://127.0.0.1:{h.port}/mcp"
            for mode in ("reevaluate", "trace", "review"):
                token = h.credentials(mode)["decision"]
                with activate(mode, token, config, root / "offline.bak", hotel=h):
                    assert json.loads(config.read_bytes())["mcpServers"][f"revmoment-{mode}"]["headers"] == {
                        "Authorization": "Bearer " + token}
                    with pytest.raises(SystemExit, match="先恢复"):
                        await wb.main(h.id)
                assert config.read_bytes() == original
            creds = h.credentials("live")
            other = next(n for n in stores if n != h.id)
            async with client(port, creds["decision"]) as ds, client(h.port, creds["query"]) as query:
                logs = (await call(ds, "list_query_logs", filters={}))["items"]
                assert logs and all(int(log["hotel_id"]) == h.id for log in logs)
                assert (await query.call_tool("configured_room_count", {"hotel_id": other})).is_error
                req = creation(replace(who("live", env="business"), hotel=h.id),
                               product=None).model_dump(mode="json")
                assert (await ds.call_tool("create_decision", {"payload": req | {"hotel_id": other}})).is_error
                d = await Decision.start(ds, req, query)
                ids[h.id] = d.did
                evidence = await d.query("configured_room_count", hotel_id=h.id)
                await d.write("record_judgment", "j", judgment_type="缺项", conclusion="待核",
                              reason="仅有配置房量", rule_refs=[], evidence_refs=evidence["evidence_refs"])
                result = await d.write("submit_decision", "s", action="wait", reason="缺少产品证据")
                assert result["body"]["hotel_id"] == h.id
            async with client(port, h.credentials("trace")["decision"]) as session:
                child = await Decision.start(session, req | {"mode": "trace", "parent_decision_id": d.did,
                                                            "request_id": str(uuid4())})
                replay = await child.write("replay_input", "read", tool="configured_room_count",
                                           arguments={"hotel_id": h.id})
                assert replay["original_call_id"] == evidence["call_id"]
                await child.write("submit_decision", "report", action="report", reason="核验")
            async with client(port, h.credentials("reevaluate")["decision"]) as session:
                reevaluation = await Decision.start(session, req | {
                    "mode": "reevaluate", "parent_decision_id": d.did, "request_id": str(uuid4())})
                ref = evidence["evidence_refs"][0]
                frozen = await reevaluation.write("replay_input", "read", metric="configured_room_count",
                                                  purpose=ref["purpose"], slot=ref["slot"])
                assert frozen["original_call_id"] == evidence["call_id"]
                await reevaluation.write("record_judgment", "j", judgment_type="重评", conclusion="待核",
                                         reason="仅有配置房量", rule_refs=[], evidence_refs=frozen["evidence_refs"])
                await reevaluation.write("submit_decision", "s", action="wait", reason="缺少产品证据",
                                         review_at="2026-12-12T20:13:00+08:00", review_signal="产品确认",
                                         gaps=[{"item": "产品条件", "impact": "无法定价", "owner": "收益经理"}])
            async with client(port, h.credentials("review")["decision"]) as session:
                diff = await call(session, "compare_decisions", parent_decision_id=d.did, decision_id=child.did)
                assert diff["trace"]["complete"]
                diff = await call(session, "compare_decisions", parent_decision_id=d.did, decision_id=reevaluation.did)
                assert diff["same_inputs"]
        for h in stores.values():
            async with client(port, h.credentials("live")["decision"]) as ds:
                assert [i["decision_id"] for i in (await call(ds, "list_decisions", filters={}))["items"]] == [ids[h.id]]
                other = next(did for n, did in ids.items() if n != h.id)
                assert (await ds.call_tool("get_decision", {"decision_id": other})).is_error
        await wb.main(35)
        original = config.read_bytes()
        # Wrong response or log must never replace the verified live configuration.
        for failure in ("configured_room_count", "list_query_logs"):
            async def mismatch(session, tool, **params):
                data = await call(session, tool, **params)
                if failure == tool:
                    if tool == "list_query_logs":
                        data["items"][0]["hotel_id"] = "35"
                    else:
                        data["visible"]["hotel_id"] = 35
                return data

            with monkeypatch.context() as patch:
                patch.setattr(check_mcp, "call", mismatch)
                with pytest.raises(SystemExit, match="酒店"):
                    await wb.main(38)
            assert config.read_bytes() == original
        with pytest.raises(ValueError):
            with activate("review", stores[38].credentials("review")["decision"], config,
                          root / "offline.bak", hotel=stores[38]):
                pytest.fail()
        assert config.read_bytes() == original

    with ExitStack() as stack:
        stack.callback(engine.dispose)
        port = stack.enter_context(serve(application({t: p for t, p in profiles.items() if p.env == "business"})))
        monkeypatch.setattr(wb, "DECISION_PORT", port)
        monkeypatch.setattr(check_mcp, "DECISION_PORT", port)
        monkeypatch.setitem(wb.OLD, "revmoment-decision", port)
        monkeypatch.setattr("workbuddy_offline.URL", f"http://127.0.0.1:{port}/mcp")
        for h in stores.values():
            cfg = Connection(h.path / "query-business-live.json", False)
            cfg.enable_ordinary(h.path / "query-business-ordinary.json")
            cfg.port = cfg.public.port = port
            server = build_server(load_ontology(), engine, archive=cfg)
            app = server.streamable_http_app(json_response=True, stateless_http=True)
            app.add_middleware(ClientAuth, token=cfg.client)
            actual = stack.enter_context(serve(app))
            file = h.path / "client-business-live.json"
            file.write_text(json.dumps(h.credentials("live") | {"semantic_port": actual}))
        stores = hotels(root)
        asyncio.run(exercise())
