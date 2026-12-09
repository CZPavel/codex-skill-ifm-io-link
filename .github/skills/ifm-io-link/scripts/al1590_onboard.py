#!/usr/bin/env python3
"""Replace the initial password on an identity-pinned AL1590 1.7.0.2."""
from __future__ import annotations

import argparse
import base64
import os
import sys

from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, ToolError
from ifm_connector.al1590 import AL1590, _mac
from ifm_connector.iot import IoTAdapter
from ifm_connector.service import ConnectorService, load_config


def _password_status(client) -> str | None:
    reply = client.direct_get("/getidentity", public_identity=True)
    return reply.get("data", {}).get("security", {}).get("passwordstatus")


def onboard(config, *, apply=False, confirm_enrollment=False, new_password_env=None):
    """Use process-scoped credentials; neither return nor persist a password."""
    permission = config.get("permissions", {})
    if (config.get("backend") != "iot" or config.get("auth_mode") != "ifm-json"
            or config.get("code_format") != "string" or not config.get("tls_leaf_sha256")
            or permission.get("model") != "AL1590" or permission.get("firmware") != "1.7.0.2" or not permission.get("serial")
            or not permission.get("mac")):
        raise ToolError("Onboarding requires enrolled AL1590 1.7.0.2, IFM JSON auth and identity pins", EXIT_SAFETY)
    current = IoTAdapter(config).client
    status = _password_status(current)
    if status != "must_change":
        raise ToolError("AL1590 is outside the initial must_change state", EXIT_SAFETY)
    master = AL1590(current, config)
    if master.name != f"ifm-AL1590-{permission['serial']}":
        raise ToolError("Device tree differs from the independently enrolled AL1590", EXIT_SAFETY)
    service = master._service("security/password/setdata")
    if not apply:
        return "AL1590 initial-password change ready. Dry-run completed."
    if not confirm_enrollment or not new_password_env:
        raise ToolError("Apply requires confirmation of enrollment and a securely saved replacement secret referenced by environment variable", EXIT_SAFETY)
    refs = config.get("auth_env", {"username": "IFM_IOT_USERNAME", "password": "IFM_IOT_PASSWORD"})
    replacement = IoTAdapter({**config, "auth_env": {"username": refs["username"], "password": new_password_env}}).client
    candidate = os.environ.get(new_password_env, "")
    if len(candidate) < 8 or candidate == os.environ.get(refs["password"]):
        raise ToolError("A distinct replacement password of at least eight characters is required", EXIT_SAFETY)
    acknowledged = True
    try:
        current._call_once(service, {"value": base64.b64encode(candidate.encode()).decode("ascii")}, "request")
    except ToolError as exc:
        acknowledged = False
        if exc.exit_code != EXIT_TRANSPORT:
            code = (exc.diagnostics or {}).get("iot_code")
            safe_code = code if type(code) is int else "unknown"
            raise ToolError(f"Password request returned IoT code {safe_code}; inspect device state", EXIT_DEVICE) from None
    try:
        identity = AL1590(replacement, config).identity() if _password_status(replacement) == "required" else {}
        verified = (identity.get("product_id") == "AL1590" and identity.get("serial_number") == permission["serial"]
                    and identity.get("firmware") == permission["firmware"]
                    and _mac(identity.get("mac")) == _mac(permission["mac"]))
    except ToolError:
        verified = False
    if not verified:
        raise ToolError("Password change was sent once; verification is incomplete. Check saved replacement access before retrying.", EXIT_DEVICE)
    return f"New credentials verified over HTTPS. Write response received={acknowledged}."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Local connector target configuration")
    parser.add_argument("--target", required=True, help="Enrolled AL1590 named target")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-enrollment", action="store_true")
    parser.add_argument("--new-password-env", help="Name of the environment variable holding the securely saved replacement")
    args = parser.parse_args(argv)
    try:
        _, target = ConnectorService(load_config(args.config)).target(args.target)
        print(onboard(target, apply=args.apply, confirm_enrollment=args.confirm_enrollment,
                      new_password_env=args.new_password_env))
    except ToolError as exc:
        print(exc.message, file=sys.stderr)
        return exc.exit_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
