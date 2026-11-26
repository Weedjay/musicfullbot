"""Run a long, isolated desktop navigation soak without connecting Musicful.

The default measured phase is ten minutes, after one complete warm-up cycle.
All navigation runs through Tk's real event loop with ``after`` callbacks.
Memory trends are observations, not arbitrary pass/fail memory thresholds.
"""
import argparse
from collections import Counter, defaultdict, deque
from contextlib import ExitStack
from datetime import datetime
import gc
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STEP_MS = 90
SAMPLE_MS = 5000
CHECKPOINT_SECONDS = 30


def distribution(samples):
    values = sorted(samples)
    if not values:
        return {'count': 0, 'p50_ms': None, 'p95_ms': None, 'max_ms': None}
    return {'count': len(values), 'p50_ms': round(statistics.median(values), 3),
            'p95_ms': round(values[max(0, math.ceil(len(values) * .95) - 1)], 3),
            'max_ms': round(values[-1], 3)}


def trend(points):
    """Describe observed slope/range; do not infer a memory leak from a limit."""
    points = [(float(t), float(value)) for t, value in points if value is not None]
    if not points:
        return {'count': 0, 'assessment': 'unavailable'}
    values = [value for _, value in points]
    result = {'count': len(points), 'first': values[0], 'last': values[-1],
              'delta': values[-1] - values[0], 'minimum': min(values), 'maximum': max(values),
              'range': max(values) - min(values)}
    if len(points) < 3:
        return dict(result, assessment='insufficient_samples')
    mean_t = statistics.mean(t for t, _ in points)
    mean_v = statistics.mean(values)
    sxx = sum((t - mean_t) ** 2 for t, _ in points)
    if not sxx:
        return dict(result, assessment='insufficient_time_span')
    slope = sum((t - mean_t) * (value - mean_v) for t, value in points) / sxx
    residual = sum((value - (mean_v + slope * (t - mean_t))) ** 2 for t, value in points)
    standard_error = math.sqrt(max(0, residual / (len(points) - 2) / sxx))
    interval = [(slope - 1.96 * standard_error) * 60, (slope + 1.96 * standard_error) * 60]
    assessment = ('flat_observed' if min(values) == max(values) else
                  'upward_linear_trend' if interval[0] > 0 else
                  'downward_linear_trend' if interval[1] < 0 else 'no_clear_linear_growth')
    return dict(result, slope_per_minute=round(slope * 60, 4),
                approximate_slope_interval_95=[round(value, 4) for value in interval], assessment=assessment)


def resource_trends(samples):
    closed = [sample for sample in samples if sample.get('phase') == 'measured' and not sample['popup_open']]
    result = {}
    for metric in ('widget_count', 'tk_image_count', 'tk_after_count', 'prompt_cache_count',
                   'private_working_set_bytes', 'working_set_bytes', 'private_commit_bytes'):
        points = [(sample['elapsed_seconds'], sample.get(metric)) for sample in closed]
        last = points[-max(3, len(points) // 3):]
        result[metric] = {'whole_run': trend(points), 'last_third': trend(last)}
    return result


class MemorySampler:
    """Read the current process; EX2 private working set has an explicit fallback.

    PROCESS_MEMORY_COUNTERS_EX2 is available on sufficiently updated Windows
    10/11. PrivateUsage is committed private memory, NOT private working set.
    https://learn.microsoft.com/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex2
    """

    def __init__(self):
        self._native = None
        self._error = None
        if sys.platform != 'win32':
            self._error = 'Current Windows process counters are unavailable on this platform.'
            return
        try:
            import ctypes
            from ctypes import wintypes
            class CountersEX(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                    (name, ctypes.c_size_t) for name in (
                        'PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                        'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage', 'QuotaNonPagedPoolUsage',
                        'PagefileUsage', 'PeakPagefileUsage', 'PrivateUsage')]
            class CountersEX2(ctypes.Structure):
                _fields_ = CountersEX._fields_ + [('PrivateWorkingSetSize', ctypes.c_size_t),
                                                 ('SharedCommitUsage', ctypes.c_ulonglong)]
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            kernel.GetCurrentProcess.argtypes = []
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            query = psapi.GetProcessMemoryInfo
            query.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            query.restype = wintypes.BOOL
            self._native = (ctypes, query, kernel.GetCurrentProcess(), CountersEX2, CountersEX)
        except (AttributeError, OSError) as error:
            self._error = f'{type(error).__name__}: {error}'

    def sample(self):
        result = {'private_working_set_bytes': None, 'working_set_bytes': None,
                  'private_commit_bytes': None, 'memory_counter_source': 'unavailable'}
        if self._native:
            ctypes, query, process, ex2, ex = self._native
            for cls, label in ((ex2, 'GetProcessMemoryInfo/EX2'), (ex, 'GetProcessMemoryInfo/EX fallback')):
                counters = cls()
                counters.cb = ctypes.sizeof(counters)
                if query(process, ctypes.byref(counters), counters.cb):
                    result.update(working_set_bytes=int(counters.WorkingSetSize),
                                  private_commit_bytes=int(counters.PrivateUsage), memory_counter_source=label)
                    if cls is ex2:
                        result['private_working_set_bytes'] = int(counters.PrivateWorkingSetSize)
                    return result
            result['memory_counter_error'] = f'WinError {ctypes.get_last_error()}'
        elif self._error:
            result['memory_counter_error'] = self._error
        return result


def source_hashes():
    files = sorted((ROOT / 'musicfull').glob('*.py'))
    files += sorted((ROOT / 'assets/premium').glob('*.png'))
    files += [ROOT / name for name in ('prompt_catalog_v2.json', 'main.py', 'tools/check_desktop_soak.py')]
    return {str(path.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files}


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def write_report(path, value):
    """Preserve a valid checkpoint if the process is interrupted mid-write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def widget_count(root):
    pending, count = [root], 0
    while pending:
        widget = pending.pop()
        count += 1
        pending.extend(widget.winfo_children())
    return count


class DesktopSoak:
    def __init__(self, app, seconds, result, report):
        self.app, self.seconds, self.result, self.report = app, seconds, result, report
        self.memory = MemorySampler()
        self.jobs = set()
        self.finished = False
        self.phase = 'warmup'
        self.started = time.perf_counter()
        self.measured_started = None
        self.measured_ended = None
        self.cycle = self.index = 0
        self.last_checkpoint = self.started
        self.counts = {'warmup': Counter(), 'measured': Counter()}
        self.latencies = {'warmup': defaultdict(lambda: deque(maxlen=10000)),
                          'measured': defaultdict(lambda: deque(maxlen=10000))}
        self.idle_latencies = {'warmup': defaultdict(lambda: deque(maxlen=10000)),
                               'measured': defaultdict(lambda: deque(maxlen=10000))}
        self.lag = deque(maxlen=10000)
        self.samples = []
        self.menus = {name: getattr(app, name) for name in
                      ('category_menu', 'subcategory_menu', 'prompt_menu', 'library_list')}
        self.categories = list(app.category_buttons)
        self.variations = {name: list(app._variations_by_category[name]) for name in self.categories}
        from musicfull.storage import load_default_library
        defaults = load_default_library()
        self.expected_variation_sizes = Counter((p['category'], p['subcategory']) for p in defaults)
        if (len(app.pages) != 5 or len(app.store.library) != len(defaults)
                or set(self.categories) != {p['category'] for p in defaults}):
            raise AssertionError('The soak requires the complete current factory catalog.')
        self.library_hash = canonical_hash(app.store.library)
        self.operations = self._plan()
        self.result.update(categories=len(self.categories), variations_per_category={k: len(v) for k, v in self.variations.items()}, pages=list(app.pages),
                           loaded_library_sha256=self.library_hash, plan_operations_per_cycle=len(self.operations))

    def schedule(self, milliseconds, callback, *, idle=False):
        job = None
        def invoke():
            self.jobs.discard(job)
            callback()
        job = self.app.after_idle(invoke) if idle else self.app.after(milliseconds, invoke)
        self.jobs.add(job)
        return job

    def close_menus(self):
        for menu in self.menus.values():
            menu.close_dropdown()

    def _variation(self, value):
        self.app.subcategory.set(value)
        self.app.refresh_prompt_choices()
        if len(self.app.pool()) != self.expected_variation_sizes[(self.app.category.get(), value)]:
            raise AssertionError('A variation did not retain its factory prompt count.')

    def _menu_search(self, name):
        menu = self.menus[name]
        if menu._popup is None:
            raise AssertionError(f'The {name} popup failed to open.')
        values = list(menu.cget('values'))
        chosen = values[self.cycle % len(values)]
        query = chosen.partition(' · ')[0].split()[0]
        menu._search_entry.delete(0, 'end')
        menu._search_entry.insert(0, query)
        menu._filter_options()
        if not menu._filtered_values:
            raise AssertionError(f'The {name} search lost a known option.')
        menu._option_list.move_selection(1)

    def _history_page(self, number):
        self.app.move_history(number - self.app.history_page)
        if len(self.app.history_map) != 100:
            raise AssertionError('Synthetic history pagination lost records.')

    def _activity(self):
        self.app.log(f'[TESTE LOCAL] Ciclo de navegação {self.cycle + 1}; nenhuma música enviada.')
        self.app.logger.info('Desktop soak cycle %s; no browser access.', self.cycle + 1)

    def _plan(self):
        app, plan = self.app, []
        def add(kind, action):
            plan.append((kind, action))
        def popup(name, page):
            add('page_switch', lambda page=page: app.show_page(page))
            add('popup_open', lambda name=name: self.menus[name]._open_dropdown_menu())
            add('popup_search', lambda name=name: self._menu_search(name))
            add('popup_close', lambda name=name: self.menus[name].close_dropdown())
        for page in app.pages:
            add('page_switch', lambda page=page: app.show_page(page))
        add('page_switch', lambda: app.show_page('Criar músicas'))
        for index, category in enumerate(self.categories):
            add('category_switch', lambda category=category: app.select_category(category))
            for variation_index, variation in enumerate(self.variations[category]):
                add('variation_switch', lambda variation=variation: self._variation(variation))
                if variation_index in (2, 7):
                    add('prompt_draw', app.draw)
            if index % 5 == 0:
                popup('subcategory_menu', 'Criar músicas')
                popup('prompt_menu', 'Criar músicas')
        popup('category_menu', 'Criar músicas')
        popup('library_list', 'Biblioteca de prompts')
        add('page_switch', lambda: app.show_page('Histórico'))
        for page in range(10):
            add('history_page', lambda page=page: self._history_page(page))
        add('page_switch', lambda: app.show_page('Diagnóstico'))
        add('activity', self._activity)
        add('diagnostic_refresh', lambda: app.refresh_diagnostics(force=True))
        add('page_switch', lambda: app.show_page('Criar músicas'))
        add('popup_cleanup', self.close_menus)
        return plan

    def start(self):
        self.schedule(100, self.step)

    def step(self, due=None):
        if self.finished or self.app.closing:
            return
        if self.result['callback_errors'] or self.result['dialogs']:
            self.finish('callback_or_dialog_error')
            return
        if due is not None and self.phase == 'measured':
            self.lag.append(max(0, (time.perf_counter() - due) * 1000))
        kind, action = self.operations[self.index]
        started = time.perf_counter()
        phase = self.phase
        try:
            action()
        except Exception:
            self.result['operation_errors'].append({'kind': kind, 'traceback': traceback.format_exc()})
            self.finish('operation_error')
            return
        self.counts[phase][kind] += 1
        self.latencies[phase][kind].append((time.perf_counter() - started) * 1000)
        def settled():
            if self.finished or self.app.closing:
                return
            self.idle_latencies[phase][kind].append((time.perf_counter() - started) * 1000)
            self.index += 1
            if self.index == len(self.operations):
                self.index = 0
                if self.phase == 'warmup':
                    self.begin_measurement()
                else:
                    self.cycle += 1
            if not self.finished:
                due = time.perf_counter() + STEP_MS / 1000
                self.schedule(STEP_MS, lambda due=due: self.step(due))
        self.schedule(0, settled, idle=True)

    def sample(self, phase='measured'):
        now = time.perf_counter()
        data = {'phase': phase, 'elapsed_seconds': round(now - (self.measured_started or now), 4),
                'cycle': self.cycle, 'popup_open': any(menu._popup is not None for menu in self.menus.values()),
                'widget_count': widget_count(self.app),
                'tk_image_count': len(self.app.tk.splitlist(self.app.tk.call('image', 'names'))),
                'tk_after_count': len(self.app.tk.splitlist(self.app.tk.call('after', 'info'))),
                'prompt_cache_count': len(self.app._prompt_map_cache), **self.memory.sample()}
        self.samples.append(data)
        return data

    def begin_measurement(self):
        self.close_menus()
        gc.collect()
        self.result['warmup_seconds'] = round(time.perf_counter() - self.started, 4)
        self.phase = 'measured'
        self.measured_started = time.perf_counter()
        self.result['status'] = 'measuring'
        self.result['baseline'] = self.sample()
        self.schedule(round(self.seconds * 1000), lambda: self.finish('duration_completed'))
        self.schedule(SAMPLE_MS, self.sample_tick)
        self.checkpoint()

    def sample_tick(self):
        if self.finished or self.app.closing:
            return
        self.sample()
        if time.perf_counter() - self.last_checkpoint >= CHECKPOINT_SECONDS:
            self.checkpoint()
        self.schedule(SAMPLE_MS, self.sample_tick)

    def checkpoint(self):
        self.summarize()
        write_report(self.report, self.result)
        self.last_checkpoint = time.perf_counter()
        print(json.dumps({'status': self.result['status'], 'elapsed_seconds': self.result.get('measured_seconds', 0),
                          'cycles': self.cycle, 'operations': sum(self.counts['measured'].values()),
                          'samples': len(self.samples)}), flush=True)

    def summarize(self):
        self.result['operation_counts'] = {phase: dict(counts) for phase, counts in self.counts.items()}
        self.result['action_latencies'] = {phase: {kind: distribution(values) for kind, values in group.items()}
                                           for phase, group in self.latencies.items()}
        self.result['until_idle_latencies'] = {phase: {kind: distribution(values) for kind, values in group.items()}
                                               for phase, group in self.idle_latencies.items()}
        self.result['event_loop_lag'] = distribution(self.lag)
        self.result['completed_measured_cycles'] = self.cycle
        ended = self.measured_ended or time.perf_counter()
        self.result['measured_seconds'] = round(ended - self.measured_started, 4) if self.measured_started else 0
        self.result['samples'] = self.samples
        self.result['resource_trends'] = resource_trends(self.samples)

    def cancel_jobs(self):
        for job in list(self.jobs):
            try:
                self.app.after_cancel(job)
            except Exception:
                pass
            self.jobs.discard(job)

    def finish(self, reason):
        if self.finished:
            return
        self.finished = True
        self.measured_ended = time.perf_counter()
        self.result['status'] = reason
        self.cancel_jobs()
        self.close_menus()
        if self.measured_started:
            self.result['final_before_gc'] = self.sample()
            gc.collect()
            self.result['final_after_gc'] = self.sample('post_gc')
        self.result['library_unchanged'] = canonical_hash(self.app.store.library) == self.library_hash
        self.summarize()
        self.app.close()
        # Idle worker has no driver by design; still bound this test's own Tk
        # wait in case an unrelated UI shutdown regression occurs.
        self.schedule(15000, self.force_close)

    def force_close(self):
        self.result['cleanup_errors'].append('App did not finish closing within 15 seconds.')
        self.app.worker.stop.set()
        self.app.worker.submit('close', {})
        try:
            self.app.diagnostics.close()
        finally:
            self.app.destroy()


def run(seconds, report):
    from musicfull.diagnostics import environment_info, redact_text
    import musicfull.storage as storage
    import musicfull.tasks as tasks
    import musicfull.musicful as musicful
    import musicfull.browser as browser
    result = {'success': False, 'status': 'starting', 'requested_measured_seconds': seconds,
              'started_at': datetime.now().astimezone().isoformat(timespec='seconds'),
              'environment': environment_info(), 'live_musicful': False, 'browser_connection_allowed': False,
              'synthetic_history_records': 1000, 'synthetic_activity_lines': 350, 'synthetic_diagnostic_records': 2005,
              'callback_errors': [], 'operation_errors': [], 'cleanup_errors': [], 'dialogs': [],
              'forbidden_browser_requests': [], 'source_hashes_before': source_hashes(),
              'measurement_notes': [
                  'One full navigation cycle warms all five pages, all current factory categories and variations before baseline.',
                  'action_latencies measure synchronous callbacks; until_idle_latencies also include pending Tk idle work.',
                  'event_loop_lag measures callback scheduling delay; no nested app.update loop is used during the soak.',
                  'Resource trends use closed-popup measured samples. The last third helps distinguish continued growth from an observed plateau.',
                  'Slope intervals are descriptive OLS approximations; autocorrelation and allocator behavior prevent leak-proof conclusions.',
                  'No arbitrary memory ceiling determines success. Private working set and private committed bytes are different counters.',
                  'GC is forced once before baseline and once after measurement; raw pre-GC and post-GC final samples are both retained.',
                  'The harness itself retains bounded latency deques and resource samples, contributing some allocation.',
                  'This measures source UI stability, not real audio generation or EXE extraction startup.']}
    write_report(report, result)
    temporary = tempfile.TemporaryDirectory(prefix='musicfull-desktop-soak-')
    directory = Path(temporary.name)
    app = controller = None
    workers = []
    real_init = tasks.Worker.__init__
    def tracked_worker_init(worker, events):
        real_init(worker, events)
        workers.append(worker)
    def forbidden(*values, **options):
        result['forbidden_browser_requests'].append('Browser/SDK startup requested during isolated soak.')
        raise AssertionError('Browser access is forbidden in the desktop soak.')
    def dialog(kind, *values, **options):
        result['dialogs'].append({'kind': kind, 'text': redact_text(' '.join(str(value) for value in values))[:4000]})
    try:
        with ExitStack() as patches:
            for module in (storage, tasks, musicful, browser):
                patches.enter_context(patch.object(module, 'DATA', directory))
            import musicfull.ui as ui
            patches.enter_context(patch.object(ui, 'DATA', directory))
            patches.enter_context(patch.object(tasks.Worker, '__init__', tracked_worker_init))
            patches.enter_context(patch('musicfull.tasks.connect', side_effect=forbidden))
            patches.enter_context(patch('playwright.async_api.async_playwright', side_effect=forbidden))
            for name in ('showerror', 'showwarning', 'showinfo'):
                patches.enter_context(patch.object(ui.messagebox, name, lambda *args, kind=name, **kw: dialog(kind, *args, **kw)))
            try:
                started = time.perf_counter()
                app = ui.App(start_maximized=False)
                original_exception_handler = app.report_callback_exception
                def on_callback_error(exc_type, error, tb):
                    result['callback_errors'].append(redact_text(''.join(traceback.format_exception(exc_type, error, tb))))
                    original_exception_handler(exc_type, error, tb)
                app.report_callback_exception = on_callback_error
                real_submit = app.worker.submit
                def guarded_submit(command, options):
                    if command not in ('close', 'stop'):
                        return forbidden(command, options)
                    return real_submit(command, options)
                app.worker.submit = guarded_submit
                app.geometry('1440x950')
                app.update()
                result['startup_ms'] = round((time.perf_counter() - started) * 1000, 3)
                result['actual_window'] = [app.winfo_width(), app.winfo_height()]
                result['category_art_sha256'] = {name: hashlib.sha256((ROOT / 'assets/premium' / asset).read_bytes()).hexdigest()
                                                  for name, asset in ui.CATEGORY_ASSETS.items()}
                app.store.history = [{'file': f'{number}.mp3', 'path': str(directory / 'synthetic-mp3' / f'{number}.mp3'),
                                      'date': '2026-11-14T12:00:00-03:00', 'track_id': f'soak-{number:04d}',
                                      'category': 'Local soak fixture', 'prompt': 'Synthetic instrumental history; no audio generated.'}
                                     for number in range(1, 1001)]
                app.store.save_history()
                app.refresh_history()
                for number in range(350):
                    app.log(f'[TESTE LOCAL] Registro visual sintético {number}.')
                for number in range(2005):
                    app.logger.info('Desktop soak synthetic diagnostic record %s.', number)
                controller = DesktopSoak(app, seconds, result, report)
                result['status'] = 'warming_up'
                controller.start()
                app.mainloop()
                if not controller.finished:
                    result['status'] = 'closed_before_duration'
            finally:
                if controller is not None:
                    controller.cancel_jobs()
                    controller.summarize()
                    result['harness_timers_cancelled'] = not controller.jobs
                if app is not None:
                    try:
                        if app.winfo_exists() and not app.closing:
                            app.close()
                        deadline = time.monotonic() + 15
                        while app.winfo_exists() and time.monotonic() < deadline:
                            app.update()
                            time.sleep(.01)
                    except Exception:
                        pass
                for worker in workers:
                    worker.stop.set()
                    worker.commands.put(('close', {}))
                    worker.thread.join(timeout=5)
                    if worker.thread.is_alive():
                        result['cleanup_errors'].append('An isolated worker did not terminate.')
                if app is not None:
                    try:
                        app.diagnostics.close()
                        if app.winfo_exists():
                            app.destroy()
                    except Exception:
                        pass
                    result['timers_cancelled'] = all(getattr(app, name, None) is None for name in
                                                    ('poll_job', 'status_animation_job', 'session_clock_job', 'maximize_job'))
                    result['worker_closed'] = not app.worker.thread.is_alive()
                else:
                    # Constructor failures can occur after Worker has started.
                    import tkinter
                    partial = tkinter._default_root
                    if partial is not None:
                        try:
                            partial.destroy()
                        except Exception:
                            pass
                logging.shutdown()
    except BaseException as error:
        result['status'] = 'interrupted' if isinstance(error, KeyboardInterrupt) else 'failed'
        result['error'] = redact_text(f'{type(error).__name__}: {error}')
        result['traceback'] = redact_text(traceback.format_exc())
    finally:
        try:
            temporary.cleanup()
            result['temporary_data_removed'] = not directory.exists()
        except Exception as error:
            result['cleanup_errors'].append(redact_text(f'{type(error).__name__}: {error}'))
            result['temporary_data_removed'] = False
        try:
            result['source_hashes_after'] = source_hashes()
            result['sources_unchanged'] = result['source_hashes_before'] == result['source_hashes_after']
        except (OSError, ValueError) as error:
            result['source_hash_error'] = redact_text(f'{type(error).__name__}: {error}')
            result['sources_unchanged'] = False
        result['finished_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
        result['success'] = (result['status'] == 'duration_completed' and not any(result[key] for key in
                             ('callback_errors', 'operation_errors', 'cleanup_errors', 'dialogs', 'forbidden_browser_requests'))
                             and result.get('worker_closed', False) and result.get('timers_cancelled', False)
                             and result.get('harness_timers_cancelled', False)
                             and result.get('library_unchanged', False) and result['temporary_data_removed'] and result['sources_unchanged'])
        write_report(report, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=600, help='Measured seconds after one complete warm-up cycle (default: 600).')
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/catalog-studio/desktop-soak.json')
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('--seconds must be a finite positive value.')
    result = run(args.seconds, args.report)
    print(json.dumps({'success': result['success'], 'status': result['status'],
                      'report': str(args.report.resolve()), 'measured_seconds': result.get('measured_seconds', 0),
                      'operations': sum(result.get('operation_counts', {}).get('measured', {}).values())}, ensure_ascii=False), flush=True)
    return 0 if result['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
