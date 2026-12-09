"""Camera-side automatic imager workflow exercised over loopback XML-RPC."""
import json
from pathlib import Path
import time
import pytest
from ifm_connector.vision import O2DAdapter
from ifm_connector.vision_simulator import VisionSimulator
from ifm_connector.service import ConnectorService, error_result

ROI = {'center_x':320,'center_y':240,'width':320,'height':240}

@pytest.fixture
def camera(tmp_path):
    with VisionSimulator() as sim:
        config=sim.config();config['backup_dir']=str(tmp_path/'backup')
        yield sim,O2DAdapter(config)


def test_automatic_workflow_saves_camera_applied_results_without_setters(camera):
    sim,cam=camera
    calls=[];original=sim.state.rpc
    def recorded(path,method,args):
        calls.append(method);return original(path,method,args)
    sim.state.rpc=recorded
    result=cam.execute('application-auto-imager',{'index':1,'roi':ROI,'apply':True})
    assert result['saved_verified'] and not result['acquisition_performed']
    assert result['persisted']=={'ExposureTime':'2500','AnalogGainFactor':'2'}
    assert result['persisted_focus_m']==.42
    assert calls.count('save')==1
    assert 'setParameter' not in calls
    assert sim.state.count==0 and sim.state.session is None
    assert Path(result['backup'],'manifest.json').is_file()


def test_preview_and_wrong_firmware_do_not_calibrate(camera):
    sim,cam=camera
    assert cam.execute('application-auto-imager',{'index':1,'roi':ROI})['apply'] is False
    original=cam.identity
    def unverified():
        info=original();info['source']='live';info['software']={'IFM_Software':'unknown'};return info
    cam.identity=unverified
    with pytest.raises(ValueError,match='verified only'):
        cam.execute('application-auto-imager',{'index':1,'roi':ROI,'apply':True})
    assert sim.state.applications[1]['imagers'][1]['ExposureTime']=='1000'


@pytest.mark.parametrize('failure',['roi','focus','exposure','deadline'])
def test_automatic_failures_cleanup_and_never_save(camera,failure):
    sim,cam=camera;original=sim.state.rpc;calls=[]
    def faulty(path,method,args):
        calls.append(method)
        if failure=='focus' and method=='getAutofocusDistances': return ''
        if failure=='exposure' and method=='getAutoExposureResult': return '{}'
        if failure=='deadline' and method=='getProgressCalculateAutofocus': return 0
        return original(path,method,args)
    sim.state.rpc=faulty
    roi=ROI if failure!='roi' else dict(ROI,center_x=-30)
    with pytest.raises((ValueError,RuntimeError,TimeoutError)):
        cam.execute('application-auto-imager',{'index':1,'roi':roi,'duration':1,'apply':True})
    assert 'save' not in calls
    assert sim.state.session is None and sim.state.editing is None
    if failure=='deadline': assert 'stopCalculateAutofocus' in calls


def test_service_validation_and_permissions(camera):
    sim,cam=camera
    config=cam.config
    service=ConnectorService({'targets':{'camera':config}})
    assert service.execute('application-auto-imager','camera',{'index':1,'roi':ROI,'apply':True})['data']['saved_verified']
    config['permissions']['operations'].remove('application-auto-imager')
    with pytest.raises(Exception): service.execute('application-auto-imager','camera',{'index':1,'roi':ROI,'apply':True})


def test_idle_progress_with_previous_values_does_not_confirm_autofocus(camera):
    sim, adapter = camera
    arguments = {'index': 1, 'roi': ROI, 'apply': True}
    adapter.execute('application-auto-imager', arguments)
    with pytest.raises(RuntimeError, match='without observed progress'):
        adapter.execute('application-auto-imager', arguments)
    assert sim.state.session is None


def test_save_timeout_keeps_uncertain_context(camera):
    sim,cam=camera;sim.state.scenario='uncertain-save';cam.timeout=.15
    with pytest.raises(TimeoutError) as caught:
        cam.execute('application-auto-imager',{'index':1,'roi':ROI,'apply':True})
    result,_=error_result('application-auto-imager',caught.value,'camera')
    assert result['error']['outcome']=='unknown' and result['error']['retry_safe'] is False
    assert result['error']['phase']=='save_request_sent'
    time.sleep(1.2)
    assert sim.state.applications[1]['imagers'][1]['ExposureTime']=='2500'
