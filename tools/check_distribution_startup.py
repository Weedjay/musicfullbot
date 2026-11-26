"""Compare isolated packaged smoke checks, including the bootloader process.

Cache state is uncontrolled. Total time is measured externally; UI readiness is
estimated by subtracting the app's timed smoke-check phase and adding its
internal UI-ready interval. It is not a hardware-independent cold-start score.
"""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from musicfull.version import APP_VERSION, BUILD_ID
from musicfull.storage import load_default_library
from musicfull.visual_assets import CATEGORY_ASSETS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--onefile', type=Path, required=True)
    parser.add_argument('--onedir', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    assert 1 <= args.repeats <= 5
    args.report.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for index in range(args.repeats):
        for label, executable in (('onefile', args.onefile), ('onedir', args.onedir)):
            executable = executable.resolve()
            assert executable.is_relative_to(ROOT) and executable.is_file(), executable
            report = args.report.with_name(f'packaged-{label}-{index + 1}.json').resolve()
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            started = time.perf_counter()
            process = subprocess.Popen([str(executable), '--self-test-report', str(report)],
                                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                stdout, stderr = process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                # Only the process tree started by this isolated check.
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                               capture_output=True, timeout=10, check=False)
                raise RuntimeError(f'Packaged smoke check timed out: {label}, PID {process.pid}')
            elapsed = time.perf_counter() - started
            result = json.loads(report.read_text(encoding='utf-8'))
            assert process.returncode == 0 and result.get('success'), (process.returncode, result)
            assert result['version'] == APP_VERSION and result['build'] == BUILD_ID
            assert result['distribution'] == label
            assert result['library'] == result['prompt_pack'] == len(load_default_library())
            assert result['categories'] == result['distinct_category_art'] == len(CATEGORY_ASSETS)
            assert result['max_prompt_characters'] <= 170 and result['isolated_data']
            record = {'distribution': label, 'iteration': index + 1,
                      'total_process_seconds': round(elapsed, 4),
                      'internal_ui_ready_seconds': result['ui_ready_seconds'],
                      'internal_smoke_seconds': result['self_test_seconds'],
                      'estimated_process_to_ui_seconds': round(elapsed - result['self_test_seconds'] + result['ui_ready_seconds'], 4),
                      'stdout': stdout.decode('utf-8', errors='replace'),
                      'stderr': stderr.decode('utf-8', errors='replace'), 'success': True}
            records.append(record)
            print(json.dumps(record), flush=True)
    summary = {label: {key: round(statistics.median(record[key] for record in records if record['distribution'] == label), 4)
                       for key in ('total_process_seconds', 'estimated_process_to_ui_seconds', 'internal_ui_ready_seconds')}
               for label in ('onefile', 'onedir')}
    output = {'success': True, 'records': records, 'medians': summary,
              'cache_state': 'uncontrolled; alternating repeated starts on the same host',
              'ui_time_is_estimated': True, 'live_musicful': False,
              'method': __doc__}
    args.report.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
