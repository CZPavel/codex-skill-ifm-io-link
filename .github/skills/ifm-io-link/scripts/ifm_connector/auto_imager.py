"""Bounded camera-side AF/AE using the verified O2D542 imager contract."""
from contextlib import contextmanager
import json
import math
import time

VERIFIED_FIRMWARE = {'1.25.9509', '1.33.30'}


def finite_number(value, name):
    if isinstance(value, bool):
        raise ValueError(f'{name} must be a finite number')
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f'{name} must be a finite number')
    return number


def verify_request(identity, arguments):
    firmware = identity.get('software', {}).get('IFM_Software')
    if identity.get('source') != 'simulator' and (identity.get('model') != 'O2D542' or firmware not in VERIFIED_FIRMWARE):
        raise ValueError('Automatic imager calibration is verified only for O2D542 firmware ' + ', '.join(sorted(VERIFIED_FIRMWARE)))
    roi = arguments.get('roi')
    keys = {'center_x', 'center_y', 'width', 'height'}
    if not isinstance(roi, dict) or set(roi) != keys:
        raise ValueError('roi must contain center_x, center_y, width and height')
    numbers = {name: finite_number(value, 'roi.' + name) for name, value in roi.items()}
    if numbers['width'] <= 0 or numbers['height'] <= 0:
        raise ValueError('ROI dimensions must be positive')
    low = finite_number(arguments.get('min_gain', 1), 'min_gain')
    high = finite_number(arguments.get('max_gain', 4), 'max_gain')
    ratio = finite_number(arguments.get('saturated_ratio', .02), 'saturated_ratio')
    duration = finite_number(arguments.get('duration', 90), 'duration')
    if not 1 <= low <= high <= 16 or not 0 < ratio < 1 or not 1 <= duration <= 180:
        raise ValueError('AF/AE requires gain 1..16, a saturation ratio between 0 and 1, duration 1..180 seconds')


@contextmanager
def bounded_timeout(camera, deadline):
    previous = camera.timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Automatic imager calibration total deadline exceeded')
    camera.timeout = min(previous, remaining)
    try:
        yield
    finally:
        camera.timeout = previous


def run(camera, arguments):
    deadline = time.monotonic() + float(arguments.get('duration', 90))
    def rpc(path, method, *values):
        with bounded_timeout(camera, deadline):
            return camera._rpc(path, method, *values)
    def poll(path, method, session):
        history = []
        while True:
            value = rpc(path, method)
            progress = float(value) if method == 'isConfigurationDone' and isinstance(value, bool) else finite_number(value, method)
            history.append(progress)
            if progress >= 1:
                return history
            rpc(session, 'heartbeat', 30)
            time.sleep(min(.2, max(0, deadline - time.monotonic())))
    index, imager_id = int(arguments['index']), int(arguments.get('imager_index', 1))
    with camera._application(index) as (session, application):
        imager = application + f'imager_{imager_id:03d}/'
        imagers = rpc(application, 'getImagerConfigList')
        if imager_id not in {int(item['Id']) for item in imagers}:
            raise ValueError('Imager is absent from the actual application')
        hwroi = rpc(application, 'getParameter', 'HWROI')
        hwroi = json.loads(hwroi) if isinstance(hwroi, str) else hwroi
        rectangle = {name: finite_number(value, name) for name, value in arguments['roi'].items()}
        for axis, dimension in (('x', 'width'), ('y', 'height')):
            start = rectangle['center_' + axis] - rectangle[dimension] / 2
            if start < float(hwroi[axis]) or start + rectangle[dimension] > float(hwroi[axis]) + float(hwroi[dimension]):
                raise ValueError('Automatic calibration ROI extends outside the actual HWROI')
        roi = dict(rectangle, id=0, group=0, type='Rect', angle=0)
        before = rpc(imager, 'getAllParameters')
        before_focus = finite_number(rpc(application, 'getParameter', 'FocusDistance'), 'FocusDistance')
        evidence = {'index': index, 'imager_index': imager_id, 'roi': roi,
                    'before': before, 'HWROI': hwroi, 'method': 'camera XML-RPC AF/AE',
                    'units': {'ExposureTime': 'microseconds', 'AnalogGainFactor': 'factor', 'FocusDistance': 'metres'}}
        started = False
        try:
            # Set the flag before send because a lost start response is uncertain.
            started = True
            rpc(imager, 'startCalculateAutofocus', json.dumps({'ROIs': [roi]}))
            evidence['af_progress'] = poll(imager, 'getProgressCalculateAutofocus', session)
            distances = rpc(imager, 'getAutofocusDistances')
            candidates = [finite_number(item, 'focus candidate') for item in (distances.split(',') if isinstance(distances, str) else distances) if str(item).strip()]
            candidates = [item for item in candidates if item > 0]
            focus = finite_number(rpc(application, 'getParameter', 'FocusDistance'), 'FocusDistance')
            if not candidates or not any(math.isclose(focus, item, abs_tol=.001) for item in candidates):
                raise RuntimeError('Autofocus returned no candidate matching its applied focus position')
            if evidence['af_progress'] == [1.0] and math.isclose(focus, before_focus, abs_tol=.000001):
                raise RuntimeError('Autofocus reported completion without observed progress or a changed focus')
            evidence['focus_candidates_m'] = candidates
            evidence['focus_m'] = focus
            started = False
        except Exception as primary:
            if started:
                try:
                    camera._rpc(imager, 'stopCalculateAutofocus')
                except Exception as cleanup:
                    primary.add_note('Stop autofocus failed: ' + str(cleanup))
            raise
        rpc(imager, 'startCalculateExposureTime', json.dumps({'ROIs': [roi],
            'minAnalogGainFactor': arguments.get('min_gain', 1), 'maxAnalogGainFactor': arguments.get('max_gain', 4),
            'saturatedRatio': arguments.get('saturated_ratio', .02)}))
        evidence['ae_progress'] = poll(imager, 'getProgressCalculateExposureTime', session)
        auto = rpc(imager, 'getAutoExposureResult')
        auto = json.loads(auto) if isinstance(auto, str) else auto
        if not isinstance(auto, dict) or not {'exposureTime', 'analogGainFactor'} <= set(auto):
            raise RuntimeError('Automatic exposure returned no usable exposureTime and analogGainFactor')
        actual = rpc(imager, 'getAllParameters')
        expected = {'ExposureTime': finite_number(auto['exposureTime'], 'exposureTime'),
                    'AnalogGainFactor': finite_number(auto['analogGainFactor'], 'analogGainFactor')}
        if expected['ExposureTime'] <= 0 or not float(arguments.get('min_gain', 1)) <= expected['AnalogGainFactor'] <= float(arguments.get('max_gain', 4)):
            raise RuntimeError('Automatic exposure result is outside requested bounds')
        if any(not math.isclose(finite_number(actual.get(key), key), value, rel_tol=1e-6) for key, value in expected.items()):
            raise RuntimeError('Automatic exposure result does not match applied imager parameters')
        if evidence['ae_progress'] == [1.0] and all(
            math.isclose(finite_number(before.get(key), key), value, rel_tol=1e-6) for key, value in expected.items()
        ):
            raise RuntimeError('Automatic exposure reported completion without observed progress or changed parameters')
        evidence['ae_result'] = auto
        evidence['validation'] = rpc(application, 'validate')
        if evidence['validation']:
            raise RuntimeError('Calibrated application failed validation')
        rpc(application, 'save')
        from .vision import MAIN_PATH
        poll(MAIN_PATH, 'isConfigurationDone', session)
    with camera._application(index) as (_, application):
        persisted = rpc(application + f'imager_{imager_id:03d}/', 'getAllParameters')
        saved_focus = finite_number(rpc(application, 'getParameter', 'FocusDistance'), 'FocusDistance')
    if any(not math.isclose(finite_number(persisted.get(key), key), value, rel_tol=1e-6) for key, value in expected.items()) or not math.isclose(saved_focus, focus, abs_tol=.001):
        raise RuntimeError('Saved AF/AE parameters differ after reopening the application')
    evidence.update(persisted={key: persisted[key] for key in expected}, persisted_focus_m=saved_focus,
                    focus_before_m=before_focus,
                    saved_verified=True, acquisition_performed=False)
    return evidence
