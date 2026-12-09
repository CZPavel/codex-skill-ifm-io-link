"""Exercise the distributed Node-RED function and one-request acquisition graph."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from conftest import ROOT, SCRIPTS
from ifm_connector.vision_simulator import VisionSimulator

FLOW = ROOT / "examples/node-red/o2d542-trigger.json"
NODE = shutil.which("node")


def test_distributed_function_correlation():
    if not NODE:
        pytest.skip("Node.js is required to execute the distributed flow function")
    program = r"""
const assert = require('node:assert/strict');
const flow = JSON.parse(require('node:fs').readFileSync(process.argv[1], 'utf8'));
const handler = new Function('msg', flow.find(n => n.type === 'function').func);
const frame = {format:'jpeg', data_base64:'/9j/2Q==', width:2, height:2};
let count = 0;
for (const ok of [true,false]) {
  for (const [correlation, match, images, expectedImage] of [
    [true,false,[frame],true], [false,true,[frame],false],
    [undefined,true,[frame],false], ['true',true,[frame],false],
    ['false',true,[frame],false], [true,true,[],false],
    [true,true,undefined,false], [true,true,[{format:'unknown',data_base64:'AA=='}],false],
    [true,true,[{format:'jpeg'}],false], [true,true,[{format:'jpeg',data_base64:''}],false]
  ]) {
    const response = handler({payload:JSON.stringify({ok:true,target:'camera',source:'simulator',
      data:{valid:true,completed:true,ok,counter:7,images,image_correlated:correlation,image_matches_counter:match}})});
    assert.equal(response[0].payload.ok,ok);
    assert.equal(response[1] !== null,expectedImage);
    assert.equal(response[2] !== null,!expectedImage);
    count++;
  }
}
for (const flags of [{valid:false,completed:true},{valid:true,completed:false}]) {
 const response = handler({payload:JSON.stringify({ok:true,data:{...flags,images:[frame],image_correlated:true}})});
 assert.equal(response[0],null); assert.equal(response[1],null); assert.ok(response[2]); count++;
}
// There is one manual entry and no graph edge returns to it or the Exec node.
const inject = flow.filter(n => n.type === 'inject');
assert.equal(inject.length,1); assert.equal(inject[0].once,false); assert.equal(inject[0].repeat,'');
const exec = flow.filter(n => n.type === 'exec'); assert.equal(exec.length,1);
assert.equal(exec[0].addpay,false);
for (const n of flow.filter(n => n.type !== 'inject')) {
 assert.ok(!(n.wires || []).flat().includes(exec[0].id));
 assert.ok(!(n.wires || []).flat().includes(inject[0].id));
}
console.log(count);
"""
    result = subprocess.run([NODE, "-e", program, str(FLOW)], capture_output=True,
                            text=True, timeout=10, check=True)
    assert result.stdout.strip() == "22"


def node_red_entry():
    configured = os.environ.get("NODE_RED_JS")
    if configured:
        return Path(configured)
    pytest.skip("Set NODE_RED_JS to an installed isolated Node-RED red.js")


@pytest.mark.parametrize("ok", [True, False])
def test_one_manual_request_launches_one_cli_and_one_trigger(tmp_path, ok):
    if not NODE:
        pytest.skip("Node.js is required")
    entry = node_red_entry()
    commands = []
    with VisionSimulator() as simulator:
        original = simulator.state.pcic

        def counted(command):
            commands.append(command)
            result = original(command)
            return result

        simulator.state.pcic = counted
        # First capture deliberately has no comparable prior image. Both judgments
        # must retain a fresh result and an image warning, with no second trigger.
        if not ok:
            simulator.state.count = 2  # deterministic next result is NOK
        config = tmp_path / "targets.json"
        config.write_text(json.dumps({"targets": {"camera": simulator.config()}}), encoding="utf-8")
        launch_log = tmp_path / "cli-launches.jsonl"
        wrapper = tmp_path / "count_cli.py"
        wrapper.write_text(
            "import json, pathlib, runpy, sys\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps(sys.argv[2:])+'\\n')\n"
            "sys.argv=sys.argv[2:]\n"
            "sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent))\n"
            "runpy.run_path(sys.argv[0],run_name='__main__')\n", encoding="utf-8")
        flow = json.loads(FLOW.read_text(encoding="utf-8"))
        exec_node = next(n for n in flow if n["type"] == "exec")
        exec_node["command"] = subprocess.list2cmdline([
            sys.executable, str(wrapper), str(launch_log), str(SCRIPTS / "ifmctl.py"),
            "--config", str(config), "--target", "camera", "--json", "trigger", "--image", "--apply"])
        for node in flow:
            if node["type"] == "debug":
                node["console"] = True
        flow_path = tmp_path / "flows.json"
        flow_path.write_text(json.dumps(flow), encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        settings = tmp_path / "settings.js"
        settings.write_text(f'module.exports={{uiHost:"127.0.0.1",uiPort:{port},logging:{{console:{{level:"info"}}}}}};', encoding="utf-8")
        log = tmp_path / "runtime.log"
        with log.open("w", encoding="utf-8") as output:
            process = subprocess.Popen([NODE, str(entry), "--settings", str(settings), "--userDir", str(tmp_path), str(flow_path)],
                                       stdout=output, stderr=subprocess.STDOUT)
            try:
                for _ in range(150):
                    if "Started flows" in log.read_text(encoding="utf-8", errors="replace"):
                        break
                    assert process.poll() is None, log.read_text(encoding="utf-8", errors="replace")
                    time.sleep(.1)
                else:
                    pytest.fail("Node-RED did not start")
                inject = next(n for n in flow if n["type"] == "inject")
                request = urllib.request.Request(f'http://127.0.0.1:{port}/inject/{inject["id"]}', data=b"", method="POST")
                with urllib.request.urlopen(request, timeout=3) as response:
                    assert response.status == 200
                for _ in range(100):
                    if "No correlated image" in log.read_text(encoding="utf-8", errors="replace"):
                        break
                    time.sleep(.1)
                runtime = log.read_text(encoding="utf-8", errors="replace")
                assert "Inspection and raw result" in runtime, runtime
                assert "No correlated image" in runtime, runtime
                # Allow queued nodes and any accidental retry a chance to execute.
                time.sleep(.5)
                assert len(launch_log.read_text(encoding="utf-8").splitlines()) == 1
                assert commands.count(b"T?") == 1, commands
                assert simulator.state.ok == int(ok)
                assert simulator.state.nok == int(not ok)
            finally:
                process.terminate()
                process.wait(timeout=8)
