"""Bounded Node-RED Admin API v2 management for one generated lab application.

No device discovery, lifecycle changes, authentication negotiation or raw flow
writes. The caller owns exact target identity/approval and private backup storage.
Exports contain configuration, NOT a restorable credentials/context backup.
"""
from __future__ import annotations

from copy import deepcopy
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from common import EXIT_SAFETY, EXIT_TRANSPORT, ToolError

TEMPLATE_VERSION = "al1590-synthetic-v1"
REQUIRED_TYPES = {"http in", "function", "http response"}
MAX_RESPONSE = 4 * 1024 * 1024


def _run_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", value):
        raise ToolError("run_id must match [a-z][a-z0-9_]{0,31}", EXIT_SAFETY)
    return value


def generate_synthetic_flow(run_id: str) -> list[dict[str, Any]]:
    """Fixed code: no I/O, context, modules, timers or untrusted code interpolation."""
    run_id = _run_id(run_id)
    p = f"ifm_lab_{run_id}_"
    payload = {"synthetic": True, "run_id": run_id, "sequence": 1,
               "input": 21, "value": 42, "quality": "synthetic"}
    return [
        {"id": p + "tab", "type": "tab", "label": f"IFM LAB {run_id}", "disabled": False,
         "info": TEMPLATE_VERSION},
        {"id": p + "input", "type": "http in", "z": p + "tab", "name": "Synthetic request",
         "url": f"/ifm-lab/{run_id}/synthetic", "method": "get", "upload": False,
         "swaggerDoc": "", "x": 160, "y": 100, "wires": [[p + "transform"]]},
        {"id": p + "transform", "type": "function", "z": p + "tab", "name": "21 times 2",
         "func": "msg.payload = " + json.dumps(payload, separators=(",", ":")) + ";\n"
                 "msg.payload.value = msg.payload.input * 2;\n"
                 "msg.headers = {'Content-Type':'application/json'};\nreturn msg;",
         "outputs": 1, "noerr": 0, "initialize": "", "finalize": "", "libs": [],
         "x": 380, "y": 100, "wires": [[p + "output"]]},
        {"id": p + "output", "type": "http response", "z": p + "tab", "name": "Synthetic JSON",
         "statusCode": "200", "headers": {}, "x": 610, "y": 100, "wires": []},
    ]


def _index(flows: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(flows, list):
        raise ToolError("flows must be an array")
    result = {}
    for node in flows:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"]:
            raise ToolError("Every flow node must have a nonempty string id")
        if node["id"] in result:
            raise ToolError("Duplicate flow node id", EXIT_SAFETY)
        result[node["id"]] = node
    return result


def _snapshot(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("rev"), str) or not value["rev"]:
        raise ToolError("Node-RED API v2 response with nonempty rev required", EXIT_TRANSPORT)
    _index(value.get("flows"))
    if "credentials" in value or any("credentials" in n for n in value["flows"]):
        raise ToolError("Unexpected credential material in flow export; use private backup handling", EXIT_SAFETY)
    return deepcopy({"rev": value["rev"], "flows": value["flows"]})


def validate_flow(flows: Any, run_id: str, available_types: list[str] | set[str]) -> dict[str, Any]:
    expected = generate_synthetic_flow(run_id)
    if _index(flows) != _index(expected):
        raise ToolError("Only the exact versioned generated synthetic template is allowed", EXIT_SAFETY)
    missing = REQUIRED_TYPES - set(available_types)
    if missing:
        raise ToolError("Required node types not confirmed in target palette", EXIT_SAFETY,
                        {"missing_types": sorted(missing)})
    return {"valid": True, "template": TEMPLATE_VERSION, "run_id": run_id,
            "required_types": sorted(REQUIRED_TYPES), "physical_io": False,
            "outbound_connections": False, "background_activity": False}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ToolError("Node-RED redirects are rejected; confirm the exact base URL", EXIT_SAFETY)


class NodeRedClient:
    def __init__(self, base_url: str, *, ssl_context: ssl.SSLContext | None = None,
                 bearer_token: str | None = None, timeout: float = 5.0,
                 allow_isolated_http: bool = False):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or any(c in base_url for c in "\r\n\\")
                or any(p in {".", ".."} for p in parsed.path.split("/"))
                or "%" in parsed.path):
            raise ToolError("Exact absolute Node-RED base URL without credentials/query required", EXIT_SAFETY)
        if parsed.scheme == "http" and (not allow_isolated_http or bearer_token):
            raise ToolError("HTTP requires explicit isolated-lab opt-in and forbids authentication", EXIT_SAFETY)
        context = ssl_context if ssl_context is not None else ssl.create_default_context()
        if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
            raise ToolError("TLS certificate and hostname verification are required", EXIT_SAFETY)
        if bearer_token is not None and (not bearer_token or any(c.isspace() for c in bearer_token)):
            raise ToolError("Invalid Node-RED bearer token", EXIT_SAFETY)
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 120:
            raise ToolError("timeout must be in (0, 120] seconds")
        self.base_url = base_url.rstrip("/")
        self._http = parsed.scheme == "http"
        self.timeout = timeout
        self._token = bearer_token
        # Ignore ambient proxies and netrc; never leak credentials via redirects.
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), _NoRedirect())

    def _request(self, method: str, endpoint: str, body: Any = None) -> Any:
        if self._http and body is not None:
            def contains_auth(value):
                if isinstance(value, dict):
                    return any((key.lower() in {"credentials", "password", "passwd", "token", "authorization", "auth"}
                                and item not in (None, "", {}, [])) or contains_auth(item)
                               for key, item in value.items())
                if isinstance(value, list):
                    return any(contains_auth(item) for item in value)
                return False
            if contains_auth(body):
                raise ToolError("Credential fields cannot be sent over isolated HTTP", EXIT_SAFETY)
        headers = {"Accept": "application/json", "Node-RED-API-Version": "v2"}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        if body is not None:
            headers.update({"Content-Type": "application/json", "Node-RED-Deployment-Type": "nodes"})
        request = urllib.request.Request(self.base_url + endpoint,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError("response too large")
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Do not echo response bodies, redirect locations or authentication material.
            raise ToolError("Node-RED HTTP request rejected", EXIT_TRANSPORT,
                            {"http_status": exc.code, "outcome": "rejected",
                             "automatic_retry": False}) from None
        except (urllib.error.URLError, OSError, ValueError, UnicodeError):
            raise ToolError("Node-RED transport/response failure", EXIT_TRANSPORT,
                            {"outcome": "unknown" if method == "POST" else "read_failed",
                             "automatic_retry": False,
                             "next_step": "Read current flows before deciding any further mutation"}) from None

    def export(self) -> dict[str, Any]:
        return _snapshot(self._request("GET", "/flows"))

    def inspect(self) -> dict[str, Any]:
        snapshot = self.export()
        return {**snapshot, "backup_scope": "flows/config nodes/subflows only",
                "credentials_backup": False, "context_backup": False,
                "runtime_settings": self._request("GET", "/settings"),
                "modules": self._request("GET", "/nodes")}

    def plan(self, run_id: str, available_types: list[str] | set[str]) -> dict[str, Any]:
        baseline = self.export()
        desired = generate_synthetic_flow(run_id)
        validation = validate_flow(desired, run_id, available_types)
        self._check_scope(baseline, run_id)
        return {"template": TEMPLATE_VERSION, "target": self.base_url, "run_id": run_id,
                "baseline": baseline, "desired": desired, "validation": validation,
                "deployment_type": "nodes", "dry_run": True,
                "changes": {"added_ids": sorted(set(_index(desired)) - set(_index(baseline["flows"]))),
                            "modified_ids": [], "removed_ids": []}}

    @staticmethod
    def _check_scope(snapshot: dict[str, Any], run_id: str) -> None:
        nodes = _index(snapshot["flows"])
        template = _index(generate_synthetic_flow(run_id))
        prefix = f"ifm_lab_{run_id}_"
        existing = {k: v for k, v in nodes.items() if k.startswith(prefix)}
        if existing and existing != template:
            raise ToolError("Lab namespace already contains modified or unknown nodes", EXIT_SAFETY)
        # A foreign route or reference could make removal affect unrelated nodes.
        for node in nodes.values():
            if node["id"] in template:
                continue
            if node.get("type") == "http in" and node.get("url") == template[prefix + "input"]["url"]:
                raise ToolError("Synthetic HTTP route is already owned by another node", EXIT_SAFETY)
            def refers(value):
                if isinstance(value, str):
                    return value in template
                if isinstance(value, list):
                    return any(refers(v) for v in value)
                if isinstance(value, dict):
                    return any(refers(v) for v in value.values())
                return False
            if refers({k: v for k, v in node.items() if k != "id"}):
                raise ToolError("Foreign nodes reference the lab namespace", EXIT_SAFETY)

    def _merge(self, baseline: dict[str, Any], current: dict[str, Any],
               desired: list[dict[str, Any]], run_id: str) -> list[dict[str, Any]]:
        self._check_scope(current, run_id)
        ids = set(_index(generate_synthetic_flow(run_id)))
        before, now = _index(baseline["flows"]), _index(current["flows"])
        conflicts = [key for key in ids if before.get(key) != now.get(key)]
        if conflicts:
            raise ToolError("Overlapping Node-RED changes; create a new reviewed plan", EXIT_SAFETY,
                            {"conflicting_ids": sorted(conflicts), "automatic_retry": False})
        return [deepcopy(n) for n in current["flows"] if n["id"] not in ids] + deepcopy(desired)

    def _post(self, current: dict[str, Any], merged: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            result = self._request("POST", "/flows", {"rev": current["rev"], "flows": merged})
        except ToolError as exc:
            if (exc.diagnostics or {}).get("http_status") == 409:
                # Refresh for review only. Never force deploy or replay a failed request.
                try:
                    rev = self.export()["rev"]
                except ToolError:
                    rev = None
                raise ToolError("Node-RED revision conflict; re-plan against current flows", EXIT_SAFETY,
                                {"http_status": 409, "current_rev": rev, "automatic_retry": False}) from None
            raise
        if not isinstance(result, dict) or not isinstance(result.get("rev"), str) or not result["rev"]:
            raise ToolError("Deploy returned no v2 revision; outcome unknown", EXIT_TRANSPORT,
                            {"outcome": "unknown", "automatic_retry": False})
        return result

    @staticmethod
    def _gate(dry_run: bool, approved: bool, runtime_reviewed: bool) -> None:
        if not isinstance(dry_run, bool):
            raise ToolError("dry_run must be a boolean", EXIT_SAFETY)
        if not dry_run and (approved is not True or runtime_reviewed is not True):
            raise ToolError("Deploy requires approval and reviewed runtime/startup effects", EXIT_SAFETY)

    def deploy(self, plan: dict[str, Any], *, dry_run: bool = True,
               approved: bool = False, runtime_reviewed: bool = False) -> dict[str, Any]:
        self._gate(dry_run, approved, runtime_reviewed)
        if plan.get("target") != self.base_url or plan.get("template") != TEMPLATE_VERSION:
            raise ToolError("Plan target/template mismatch", EXIT_SAFETY)
        run_id = _run_id(plan.get("run_id"))
        desired = generate_synthetic_flow(run_id)
        if plan.get("desired") != desired:
            raise ToolError("Modified synthetic template is not deployable", EXIT_SAFETY)
        baseline = _snapshot(plan.get("baseline"))
        self._check_scope(baseline, run_id)
        current = self.export()
        merged = self._merge(baseline, current, desired, run_id)
        receipt = {"template": TEMPLATE_VERSION, "target": self.base_url, "run_id": run_id,
                   "before": current, "after": {"rev": current["rev"], "flows": merged},
                   "dry_run": dry_run, "deployment_type": "nodes", "outcome": "planned"}
        if dry_run:
            return receipt
        if _index(current["flows"]) == _index(merged):
            receipt.update(outcome="unchanged", changed=False)
            return receipt
        result = self._post(current, merged)
        receipt["after"]["rev"] = result["rev"]
        receipt.update(outcome="accepted", changed=True)
        # Readback is separate from application execution; receipt remains usable
        # after an accepted write even if the readback transport fails.
        try:
            receipt["verification"] = self.verify(receipt)
        except ToolError:
            receipt["verification"] = {"configuration_verified": False, "outcome": "read_failed"}
        return receipt

    def verify(self, receipt: dict[str, Any]) -> dict[str, Any]:
        self._receipt(receipt)
        current = self.export()
        ids = set(_index(generate_synthetic_flow(receipt["run_id"])))
        now, intended = _index(current["flows"]), _index(receipt["after"]["flows"])
        return {"configuration_verified": all(now.get(k) == intended.get(k) for k in ids),
                "current_rev": current["rev"], "application_execution_verified": False}

    def _receipt(self, receipt: dict[str, Any]) -> None:
        if receipt.get("target") != self.base_url or receipt.get("template") != TEMPLATE_VERSION:
            raise ToolError("Receipt target/template mismatch", EXIT_SAFETY)
        run_id = _run_id(receipt.get("run_id"))
        before, after = _snapshot(receipt.get("before")), _snapshot(receipt.get("after"))
        self._check_scope(before, run_id)
        self._check_scope(after, run_id)
        ids = set(_index(generate_synthetic_flow(run_id)))
        after_owned = [n for n in after["flows"] if n["id"] in ids]
        if _index(after_owned) != _index(generate_synthetic_flow(run_id)):
            raise ToolError("Receipt does not describe the known synthetic template", EXIT_SAFETY)

    def rollback(self, receipt: dict[str, Any], *, dry_run: bool = True,
                 approved: bool = False, runtime_reviewed: bool = False) -> dict[str, Any]:
        self._gate(dry_run, approved, runtime_reviewed)
        self._receipt(receipt)
        if receipt.get("dry_run") is not False or receipt.get("outcome") not in {"accepted", "unchanged"}:
            raise ToolError("Rollback requires a real deploy receipt", EXIT_SAFETY)
        run_id = receipt["run_id"]
        ids = set(_index(generate_synthetic_flow(run_id)))
        desired = [n for n in receipt["before"]["flows"] if n["id"] in ids]
        current = self.export()
        merged = self._merge(receipt["after"], current, desired, run_id)
        result = {"dry_run": dry_run, "deployment_type": "nodes", "outcome": "planned",
                  "rev": current["rev"], "flows": merged}
        if dry_run:
            return result
        if _index(current["flows"]) == _index(merged):
            return {**result, "outcome": "unchanged"}
        result.update(self._post(current, merged), outcome="accepted")
        try:
            now = _index(self.export()["flows"])
            intended = _index(merged)
            result["configuration_verified"] = all(now.get(k) == intended.get(k) for k in ids)
        except ToolError:
            result["configuration_verified"] = False
        return result
