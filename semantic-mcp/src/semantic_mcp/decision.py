"""Authenticated, opt-in decision mode. Never falls back to an untracked local query."""

import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel
from revmoment_ontology.decision_policy import (
    POLICY,
    RESPONSE,
    VERSION,
    clean,
    digest,
    missing_guidance,
    project,
    references,
)
from revmoment_ontology.queries import fingerprints
from starlette.responses import JSONResponse


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Connection:
    def __init__(self, path, synthetic):
        profile = json.loads(Path(path).read_text())
        self.env = "synthetic" if synthetic else "business"
        self.token = profile["service_token"]
        self.client = profile["client_token"]
        self.mode = profile["mode"]
        self.ordinary = self.mode == "ordinary"
        self.public = None
        self.port = int(profile.get("port", 8768))
        # Fingerprint loaded packages, even when a profile predates a local edit.
        import revmoment_ontology

        h = hashlib.sha256()
        for folder in (Path(__file__).parent, Path(revmoment_ontology.__file__).parent):
            for f in sorted(folder.rglob("*")):
                if f.suffix in (".py", ".yaml", ".sql"):
                    h.update(str(f.relative_to(folder)).encode())
                    h.update(f.read_bytes())
        self.code = h.hexdigest()
        if (
            profile["env"] != self.env
            or len(self.token) < 32
            or len(self.client) < 32
            or self.token == self.client
        ):
            raise ValueError("invalid service profile")

    def enable_ordinary(self, path):
        if self.env != "business" or self.mode != "live":
            raise ValueError("ordinary routing requires business live profile")
        public = Connection(path, False)
        if not public.ordinary or public.token == self.token or public.port != self.port:
            raise ValueError("invalid ordinary profile")
        self.public = public

    def put(self, cid, phase, body):
        url = f"http://127.0.0.1:{self.port}/v1/internal/calls/{cid}/{phase}"
        request = Request(
            url,
            method="PUT",
            data=json.dumps(body, allow_nan=False).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        for _ in range(3):
            try:
                with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=4) as result:
                    return json.load(result)
            except HTTPError as exc:
                if exc.code < 500:
                    if exc.code == 409:
                        try:
                            reason = json.load(exc).get("error")
                        except (ValueError, AttributeError):
                            reason = None
                        if reason in ("decision_id_required", "sealed", "scope_mismatch", "ordinary_only"):
                            raise ToolError(reason) from None
                    raise ToolError("archive_rejected") from None
            except (URLError, TimeoutError, ValueError, OSError):
                pass
        raise ConnectionError("archive_unavailable")

    def invoke(self, tool, model, operation, args, params, decision_id):
        if self.public and decision_id is None:
            return self.public.invoke(tool, model, operation, args, params, None)
        if self.ordinary != (decision_id is None):
            raise ToolError("invalid_decision_context")
        cid = str(uuid4())
        arguments = {
            k: v.model_dump(mode="json") if isinstance(v, BaseModel) else v for k, v in params.items()
        }
        request = {
            "decision_id": decision_id,
            "tool": tool,
            "arguments": arguments,
            "ontology": VERSION,
            "policy": POLICY,
            "response_schema": RESPONSE,
            "code": self.code,
            "source_env": self.env,
        }
        try:
            ctx = self.put(cid, "begin", request)
        except ConnectionError:
            if not self.ordinary:
                raise ToolError("archive_unavailable") from None
            # An unconfirmed authorization is never permission to query.
            raise ToolError("ordinary_query_unavailable") from None
        if ctx["status"] != "running":
            raise ToolError("call_closed")
        start = time.monotonic()
        sql = {}
        token = fingerprints.set(sql)
        try:
            raw = operation(*args, **params)
            if model is not None:
                raw = model.model_validate(raw.model_dump(mode="json") if isinstance(raw, BaseModel) else raw)
                raw = raw.model_dump(mode="json", exclude={"call_id", "decision_id"})
            if tool == "get_entity":
                raw["matches"] = [r for r in raw["matches"] if r["hotel_id"] == ctx["hotel_id"]]
                raw["ambiguous"] = False
                raw["hint"] = None
            snapshot = clean(raw)
            view, fields = project(tool, arguments, snapshot, ctx)
            payload = {"snapshot": snapshot, "visible": view, "fields": fields}
        except Exception as exc:  # noqa: BLE001 - redact all backend errors at the trust boundary
            payload = {"error": "invalid_parameters" if isinstance(exc, ValueError) else "query_failed"}
        finally:
            fingerprints.reset(token)
        payload.update(sql=sql, elapsed_ms=int((time.monotonic() - start) * 1000))
        try:
            ack = self.put(cid, "finish", payload)
        except ConnectionError:
            logging.getLogger(__name__).warning("unconfirmed completion %s", cid)
            raise ToolError("archive_unavailable") from None
        if "error" in payload or ack.get("status") != "succeeded" or ack.get("visible_hash") != digest(view):
            raise ToolError(f"query_or_archive_failed {cid}")
        refs = references(cid, fields) if decision_id else []
        pricing = {}
        if tool == "query_stay_evidence" and ctx["mode"] in ("live", "blind"):
            pricing = {
                "pricing_guidance": (
                    "核对三项定价证据时原样引用 pricing_refs。effective_price 为执行价，"
                    "sellable_inventory 为实际可售，anchor 为同条件竞对锚价。"
                    "posted_price 仅指本店挂牌，不能替代执行价或竞对锚价。"
                ),
                "pricing_refs": [r for r in refs if r["slot"] in ("effective_price", "sellable_inventory", "anchor")],
            }
        return {
            **pricing,
            **(missing_guidance(fields) if decision_id else {}),
            "evidence_refs": refs,
            "visible": view,
            "call_id": cid,
            "decision_id": decision_id,
            "source_env": self.env,
            "archive_status": "confirmed",
            "usage": "reconciliation_only" if self.ordinary else ctx["mode"],
        }


class ClientAuth:
    def __init__(self, app, token):
        self.app = app
        self.token = ("Bearer " + token).encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not hmac.compare_digest(
            dict(scope["headers"]).get(b"authorization", b""), self.token
        ):
            return await JSONResponse({"error": "unauthorized"}, 401)(scope, receive, send)
        return await self.app(scope, receive, send)
