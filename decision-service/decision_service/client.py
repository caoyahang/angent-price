"""Client-side coordinator for a single decision. Sessions are provided by the host."""

from contextlib import asynccontextmanager
from copy import deepcopy
from uuid import uuid4

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def client(port, token):
    async with (
        httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http,
        streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        yield session


async def call(session, tool, **args):
    r = await session.call_tool(tool, args)
    if r.is_error:
        raise RuntimeError(f"{tool} failed: {r.content}")
    return r.structured_content


class Decision:
    def __init__(self, session, did, query_session=None):
        self.session, self.did, self.queries = session, did, query_session
        self._bundle = None

    @classmethod
    async def start(cls, session, payload, query_session=None):
        if payload["mode"] in ("reevaluate", "trace") and query_session is not None:
            raise ValueError("offline_only")
        result = await call(session, "create_decision", payload=payload)
        return cls(session, result["decision_id"], query_session)

    async def query(self, tool, **args):
        if self.queries is None or "decision_id" in args:
            raise ValueError("invalid_query_context")
        # A new observation (including an attempted refresh) invalidates reuse.
        self._bundle = None
        result = await call(self.queries, tool, decision_id=self.did, **args)
        if result.get("decision_id") != self.did or not result.get("call_id"):
            raise ValueError("unconfirmed_query")
        if (tool == "query_stay_evidence" and result.get("archive_status") == "confirmed"
                and args.get("observation", {}).get("kind") == "capture_slot"):
            self._bundle = deepcopy((args, result))
        return result

    def frozen_metric(self, metric_id, *, call_id, hotel_id, stay_date, observation):
        """Explicitly reuse one confirmed version. Never fetch or synthesize a new call."""
        from revmoment_ontology.decision_policy import pointer_value

        scope = dict(hotel_id=hotel_id, stay_date=stay_date, observation=observation)
        if not self._bundle or self._bundle[0] != scope:
            raise ValueError("scope_or_version_mismatch")
        result = self._bundle[1]
        if result["call_id"] != call_id or result["decision_id"] != self.did:
            raise ValueError("scope_or_version_mismatch")
        refs = [r for r in result["evidence_refs"] if r["slot"] == metric_id]
        if len(refs) != 1:
            raise ValueError("missing_or_ambiguous_metric")
        return deepcopy({
            "decision_id": self.did, "call_id": call_id, "evidence_refs": refs,
            "value": pointer_value(result["visible"], refs[0]["pointer"]),
            "status": result["visible"].get("field_status", {}).get(metric_id),
        })

    async def write(self, operation, request_id, **payload):
        return await call(
            self.session, operation, decision_id=self.did, payload=dict(request_id=request_id, **payload)
        )


async def offline_input(decision, token, request_id, *, port=8768, **selection):
    """Use only the restricted archive, even on missing or ambiguous inputs."""
    if decision.queries is not None:
        raise ValueError("offline_only")
    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False) as http:
        response = await http.post(
            f"http://127.0.0.1:{port}/v1/decisions/{decision.did}/replay",
            json=dict(request_id=request_id, **selection),
        )
        if response.is_error:
            raise RuntimeError(response.json()["error"])
        return response.json()


async def demo(ds, queries):
    from revmoment_ontology.decision_policy import DEMO_PRODUCT, PURPOSES

    d = await Decision.start(
        ds,
        {
            "request_id": str(uuid4()),
            "mode": "live",
            "trigger_type": "demo",
            "reason": "合成演练",
            "versions": {
                "skill": "demo-1",
                "policy": "sample-1",
                "config": "local",
                "orchestration": "demo-1",
            },
            "hotel_id": 35,
            "product": DEMO_PRODUCT,
            "stay_date": "2026-12-17",
            "decision_as_of": "2026-12-12T19:13:00+08:00",
        },
        queries,
    )
    data = await d.query("training_inputs", hotel_id=35, stay_date="2026-12-17", product_id="DEMO-STD")
    j = await d.write(
        "record_judgment",
        "j",
        judgment_type="comparison",
        conclusion="比较两个价格",
        reason="同一产品同一窗口，检查政策和净贡献",
        limitations=["销量仅为演练假设"],
        rule_refs=[{"rule_id": "demo-price", "condition": "产品条件相同", "hit": True, "version": "1"}],
        evidence_refs=[
            {"call_id": data["call_id"], "pointer": "/" + k, "purpose": v, "role": "support"}
            for k, v in PURPOSES.items()
        ],
    )
    ids = [j["judgment_id"]]
    for kind, price, volume in [
        ("baseline", data["visible"]["effective_price"], 8),
        ("alternative", 999, 10),
    ]:
        result = await d.write(
            "record_candidate",
            kind,
            kind=kind,
            price=price,
            currency="CNY",
            judgment_ids=ids,
            evidence_ids=[r["evidence_id"] for r in j["body"]["evidence_refs"]],
            window="19:13–21:00 UTC+8",
            expected_volume=volume,
            assumptions=f"合成假设售出 {volume} 间",
        )
    return await d.write(
        "submit_decision",
        "end",
        action="lower",
        candidate_id=result["candidate_id"],
        judgment_ids=ids,
        reason="合成情景下预计净贡献高于维持方案",
        conditions="销量假设成立",
        risk="需求可能低于预期",
        review_at="2026-12-12T20:00:00+08:00",
        valid_until="2026-12-12T21:00:00+08:00",
        review_signal="销量低于保本量则退出",
    )


if __name__ == "__main__":
    import asyncio
    import json
    from pathlib import Path

    async def run():
        tokens = json.loads(Path(".local/client-synthetic-live.json").read_text())
        async with client(8768, tokens["decision"]) as ds, client(8769, tokens["query"]) as queries:
            result = await demo(ds, queries)
            print(result["decision_id"], result["rendered"], sep="\n")

    asyncio.run(run())
