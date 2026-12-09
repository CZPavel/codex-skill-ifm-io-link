"""Verify the synthetic AL1590 flow on an isolated local Node-RED runtime."""
import json
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request

import pytest

from ifm_connector.node_red import NodeRedClient
from test_node_red_flow import node_red_entry


def test_synthetic_application_runs_and_rolls_back(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    entry = node_red_entry()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    settings = tmp_path / "settings.js"
    settings.write_text(
        f'module.exports={{uiHost:"127.0.0.1",uiPort:{port},httpAdminRoot:"/admin",'
        'httpNodeRoot:"/application",flowFile:"flows.json"};', encoding="utf-8",
    )
    (tmp_path / "flows.json").write_text("[]", encoding="utf-8")
    log = tmp_path / "runtime.log"
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen([node, str(entry), "--settings", str(settings), "--userDir", str(tmp_path)],
                                   stdout=output, stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                logs = log.read_text(encoding="utf-8", errors="replace")
                if "Started flows" in logs:
                    break
                assert process.poll() is None, logs
                time.sleep(0.1)
            else:
                pytest.fail(f"Node-RED did not start: {logs}")
            host = f"http://127.0.0.1:{port}"
            client = NodeRedClient(host + "/admin", allow_isolated_http=True)
            plan = client.plan("loopback", {"http in", "http response", "function"})
            reply = client.deploy(plan, dry_run=False, approved=True, runtime_reviewed=True)
            assert client.verify(reply)["configuration_verified"]
            endpoint = host + "/application/ifm-lab/loopback/synthetic"
            with urllib.request.urlopen(endpoint, timeout=3) as response:
                assert json.load(response) == {
                    "synthetic": True, "run_id": "loopback", "sequence": 1,
                    "input": 21, "value": 42, "quality": "synthetic",
                }
            client.rollback(reply, dry_run=False, approved=True, runtime_reviewed=True)
            assert client.export()["flows"] == []
            with pytest.raises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(endpoint, timeout=3)
            assert missing.value.code == 404
        finally:
            process.terminate()
            process.wait(timeout=8)
