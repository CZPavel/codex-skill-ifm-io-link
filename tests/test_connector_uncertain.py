"""Lost mutation responses retain context across public CLI and MCP boundaries."""
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest
from ifm_connector.vision import O2DAdapter
from ifm_connector.vision_simulator import VisionSimulator
from ifm_connector.service import ConnectorService, error_result
from ifm_connector.mcp_server import MCPServer

CLI = Path(__file__).resolve().parents[1] / '.github/skills/ifm-io-link/scripts/ifmctl.py'

@pytest.mark.parametrize('operation,scenario', [('application-import','uncertain-import'), ('application-set','uncertain-save')])
@pytest.mark.parametrize('surface', ['cli','mcp','official_mcp'])
def test_uncertain_mutation_context_and_read_only_verification(tmp_path, operation, scenario, surface):
    if surface == 'official_mcp':
        pytest.importorskip('mcp')
    with VisionSimulator() as sim:
        config = sim.config()
        config['backup_dir'] = str(tmp_path / 'backups')
        adapter = O2DAdapter(config)
        backup = adapter.backup(tmp_path/'initial')
        config['timeout'] = .15
        args = {'apply':True}
        if operation == 'application-import':
            args['path'] = str(Path(backup['path'])/'application-01.o2d5xxapp')
        else:
            args.update(index=1,imager_index=1,parameters={'ExposureTime':2000})
        calls = []
        original = sim.state.rpc
        def counted(path,method,values):
            if method in ('importApplication','save'):
                calls.append(method)
            return original(path,method,values)
        sim.state.rpc = counted
        sim.state.scenario = scenario
        cfg = {'targets':{'camera':config},'mcp':{'read_roots':[str(tmp_path)],'write_roots':[str(tmp_path)]}}
        file=tmp_path/'targets.json';file.write_text(json.dumps(cfg),encoding='utf-8')
        if surface == 'cli':
            proc=subprocess.run([sys.executable,str(CLI),'--config',str(file),'--target','camera','--json',operation,'--args',json.dumps(args)],capture_output=True,text=True,timeout=8)
            assert proc.returncode != 0
            result=json.loads(proc.stdout)
        elif surface == 'official_mcp':
            import asyncio
            from datetime import timedelta
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            async def call():
                process=StdioServerParameters(command=sys.executable,args=[str(CLI),'--config',str(file),'mcp'])
                async with stdio_client(process) as (read,write):
                    async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=8)) as client:
                        await client.initialize()
                        response=await client.call_tool('ifm_'+operation.replace('-','_'),{'target':'camera',**args})
                        assert response.isError
                        assert response.structuredContent==json.loads(response.content[0].text)
                        return response.structuredContent
            result=asyncio.run(call())
        else:
            server=MCPServer(ConnectorService(cfg));server.initialized=True
            reply=server.handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'ifm_'+operation.replace('-','_'),'arguments':{'target':'camera',**args}}})
            result=reply['result']['structuredContent']
        detail=result['error']
        assert detail['outcome']=='unknown'
        assert detail['retry_safe'] is False
        assert detail['identity']['model']=='O2D542'
        assert detail['phase']==('importApplication_request_sent' if operation=='application-import' else 'save_request_sent')
        assert Path(detail['backup_path'],'manifest.json').is_file()
        assert detail['session_cleanup']['cancel_session'] in {'PASS','FAIL'}
        assert 'notes' in detail  # Simulator lock delays cleanup until the client deadline.
        time.sleep(1.2)
        sim.state.scenario='normal'
        assert calls==(['importApplication'] if operation=='application-import' else ['save'])
        read=O2DAdapter({**config,'timeout':2})
        if operation=='application-import': assert len(read.execute('applications')['applications'])==2
        else: assert read.application_read(1)['details']['imagers']['1']['ExposureTime']=='2000'
        assert sim.state.session is None


def test_exception_notes_survive_error_serialization():
    err=TimeoutError('save response unavailable');err.add_note('cleanup connection failed')
    result,_=error_result('application-set',err,'camera')
    assert result['error']['notes']==['cleanup connection failed']


def test_doctor_and_diagnostics_empty_camera(tmp_path):
    with VisionSimulator() as sim:
        sim.state.applications.clear();sim.state.active=0
        adapter=O2DAdapter(sim.config())
        result=adapter.execute('doctor')
        assert result['reachable'] and result['identity_matches_configuration']
        assert result['application_state']=='no_application'
        assert adapter.execute('diagnostics')['application_state']=='no_application'
        with pytest.raises(ValueError, match='no active application'):
            adapter.execute('trigger', {'apply': True})
        assert sim.state.count == 0
        assert sim.state.applications=={}


def test_doctor_unreachable_target_is_actionable():
    adapter=O2DAdapter({'host':'127.0.0.1','rpc_port':1,'timeout':.05})
    result=adapter.execute('doctor')
    assert not result['reachable'] and 'transport_error' in result
    assert 'subnet' in result['guidance']
