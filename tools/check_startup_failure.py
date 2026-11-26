"""Check each startup/resource failure in a fresh Python/Tk process.

The controller never constructs Tk. Each child creates at most one App, uses
main.self_test's temporary data and never connects to Musicful. Reports retain
the child exit code, timeout status, stdout and stderr for release inspection.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CASES = {
    'theme': 'musicfull.ui.apply_theme',
    'build-create': 'musicfull.ui.App.build_create',
    'diagnostic-export': 'musicfull.ui.App.export_diagnostic_report',
    'audio-validation': 'musicfull.downloads.validate_audio',
}
FAILURE_MESSAGE = 'isolated startup/resource failure'


def write_report(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write('\n')
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_report(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {'report_error': 'Child report is not an object.'}
    except (OSError, ValueError) as error:
        return {'report_error': f'{type(error).__name__}: {error}'}


def run_case(case, report):
    """Internal child mode: one failing App construction/check per process."""
    result = {'success': False, 'case': case, 'target': CASES[case],
              'status': 'running', 'isolated_data': True, 'live_musicful': False,
              'pid': os.getpid(), 'app_instances': 0}
    write_report(report, result)
    import main as entry
    import musicfull.ui as ui
    from musicfull.tasks import Worker
    workers, apps = [], []
    real_init = ui.App.__init__

    def record_worker(*values, **options):
        worker = Worker(*values, **options)
        workers.append(worker)
        return worker

    def record_app(app, *values, **options):
        apps.append(app)
        return real_init(app, *values, **options)

    try:
        with tempfile.TemporaryDirectory(prefix='musicfull-startup-failure-report-') as temporary, \
                patch.object(ui, 'Worker', side_effect=record_worker), \
                patch.object(ui.App, '__init__', record_app), \
                patch('musicfull.tasks.connect', side_effect=AssertionError('No browser in startup checks.')), \
                patch('playwright.async_api.async_playwright', side_effect=AssertionError('No driver in startup checks.')):
            failure_report = Path(temporary) / 'failure.json'
            with patch(CASES[case], side_effect=RuntimeError(FAILURE_MESSAGE)):
                code = entry.self_test(failure_report)
            child = read_report(failure_report)
            result.update(app_instances=len(apps), self_test_exit_code=code, self_test_report=child,
                          worker_stopped=not any(worker.thread.is_alive() for worker in workers))
            diagnostics = vars(apps[-1]).get('diagnostics') if apps else None
            result['diagnostic_handler_released'] = diagnostics is None or not diagnostics.logger.handlers
            if code != 1 or child.get('success') is not False:
                raise AssertionError(f'Expected the injected self-test failure: {child}')
            if f'RuntimeError: {FAILURE_MESSAGE}' not in child.get('error', ''):
                raise AssertionError(f'The injected failure was obscured: {child}')
            if len(apps) != 1:
                raise AssertionError(f'Expected one App per process, received {len(apps)}.')
            if not result['worker_stopped'] or not result['diagnostic_handler_released']:
                raise AssertionError('A worker or diagnostic handler remained attached.')
            result.update(success=True, status='completed', expected_failure_reported=True)
    except BaseException as error:
        result.update(status='failed', error=f'{type(error).__name__}: {error}', traceback=traceback.format_exc())
    finally:
        # Evaluate production cleanup first, then recover an idle worker if a
        # test failed. Never create another root for recovery in this child.
        for worker in workers:
            if worker.thread.is_alive():
                worker.stop.set()
                worker.commands.put(('close', {}))
                worker.thread.join(timeout=5)
        for app in apps:
            diagnostics = vars(app).get('diagnostics')
            if diagnostics is not None:
                diagnostics.close()
        write_report(report, result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result['success'] else 1


def decoded(value):
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else (value or '')


def run_controller(report, timeout):
    result = {'success': False, 'status': 'running', 'isolated_data': True, 'live_musicful': False,
              'process_isolation': True, 'controller_pid': os.getpid(), 'timeout_seconds_per_case': timeout,
              'runtime_hashes': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                 for name in ('main.py', 'musicfull/tasks.py', 'tools/check_startup_failure.py')},
              'cases': []}
    directory = report.parent / (report.stem + '-cases')
    directory.mkdir(parents=True, exist_ok=True)
    write_report(report, result)
    for case, target in CASES.items():
        child_report = directory / f'{case}.json'
        # Discard only this controller's prior case report so an old success
        # cannot masquerade as the result of a child that crashed immediately.
        child_report.unlink(missing_ok=True)
        command = [sys.executable, str(Path(__file__).resolve()), '--case', case,
                   '--report', str(child_report.resolve())]
        environment = dict(os.environ, PYTHONIOENCODING='utf-8')
        started = time.perf_counter()
        record = {'case': case, 'target': target, 'timed_out': False, 'exit_code': None,
                  'stdout': '', 'stderr': '', 'report': str(child_report.resolve())}
        try:
            process = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                                     text=True, encoding='utf-8', errors='replace', timeout=timeout,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            record.update(exit_code=process.returncode, stdout=process.stdout, stderr=process.stderr)
        except subprocess.TimeoutExpired as error:
            record.update(timed_out=True, stdout=decoded(error.stdout), stderr=decoded(error.stderr))
        except OSError as error:
            record['error'] = f'{type(error).__name__}: {error}'
        record['elapsed_seconds'] = round(time.perf_counter() - started, 4)
        record['child_result'] = child = read_report(child_report)
        record['tcl_callback_errors'] = [line for line in record['stderr'].splitlines()
                                         if 'invalid command name' in line or "can't invoke" in line]
        record['success'] = (record['exit_code'] == 0 and not record['timed_out']
                             and child.get('success') is True and not record['tcl_callback_errors'])
        for key in ('expected_failure_reported', 'worker_stopped', 'diagnostic_handler_released', 'app_instances'):
            record[key] = child.get(key)
        result['cases'].append(record)
        write_report(report, result)
        print(json.dumps({'case': case, 'success': record['success'], 'exit_code': record['exit_code'],
                          'timed_out': record['timed_out'], 'elapsed_seconds': record['elapsed_seconds']}), flush=True)
    result.update(success=all(case['success'] for case in result['cases']), status='completed')
    write_report(report, result)
    return 0 if result['success'] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--case', choices=tuple(CASES), help=argparse.SUPPRESS)
    parser.add_argument('--timeout', type=float, default=45, help='Timeout per isolated child process in seconds (default: 45).')
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('--timeout must be finite and positive.')
    return run_case(args.case, args.report) if args.case else run_controller(args.report, args.timeout)


if __name__ == '__main__':
    raise SystemExit(main())
