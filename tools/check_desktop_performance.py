"""Measure the local desktop UI using isolated data, without Musicful access.

Times include Tk event processing after each user action. This measures source
startup and native controls, not network, Musicful or EXE extraction latency.
"""
import argparse
import collections
import copy
import hashlib
import json
import logging
import math
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def distribution(samples):
    ordered = sorted(samples)
    return {'count': len(samples), 'p50_ms': round(statistics.median(ordered), 3),
            'p95_ms': round(ordered[max(0, math.ceil(len(ordered) * .95) - 1)], 3),
            'max_ms': round(max(ordered), 3)}


def measure(app, action):
    started = time.perf_counter()
    action()
    app.update()
    return (time.perf_counter() - started) * 1000


def descendants(widget):
    result = [str(widget)]
    for child in widget.winfo_children():
        result.extend(descendants(child))
    return result


def publish_report(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('baseline', 'verify'), default='verify')
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/catalog-studio/performance.json')
    args = parser.parse_args()
    publish_report(args.report, {'success': False, 'mode': args.mode, 'status': 'running'})
    import musicfull.storage as storage
    import musicfull.tasks as tasks
    from musicfull.category_cards import CategoryCard
    imported = time.perf_counter()
    from musicfull.ui import App
    import_ms = (time.perf_counter() - imported) * 1000
    counters = collections.Counter()
    real_paint, real_resize = CategoryCard._paint, CategoryCard._resize

    def count_paint(card, *values, **options):
        counters['card_paint_calls'] += 1
        return real_paint(card, *values, **options)

    def count_resize(card, *values, **options):
        counters['card_resize_events'] += 1
        return real_resize(card, *values, **options)

    result = {'success': False, 'mode': args.mode, 'os': platform.platform(),
              'python': platform.python_version(), 'live_musicful': False,
              'measurement': 'source App creation and synchronous Tk updates; lazy worker already enabled',
              'sources': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                          for name in ('musicfull/ui.py', 'musicfull/category_cards.py', 'musicfull/tasks.py',
                                       'musicfull/selectors.py', 'musicfull/window_chrome.py')}}
    catalog_path = ROOT / 'prompt_catalog_v2.json'
    result['catalog_sha256'] = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix='musicfull-desktop-performance-') as directory:
        storage.DATA = tasks.DATA = Path(directory)
        # UI imports DATA by value. The process never reads the real app folder.
        import musicfull.ui as ui
        ui.DATA = Path(directory)
        app = None
        callback_errors = []
        with patch.object(CategoryCard, '_paint', count_paint), patch.object(CategoryCard, '_resize', count_resize), \
                patch('musicfull.tasks.connect', side_effect=AssertionError('No Musicful connection in desktop benchmark.')):
            try:
                started = time.perf_counter()
                app = App(start_maximized=False)
                temporary_data = Path(directory).resolve()
                assert app.store._data.resolve() == temporary_data
                assert app.diagnostics.directory.resolve() == temporary_data
                assert ui.DATA.resolve() == tasks.DATA.resolve() == storage.DATA.resolve() == temporary_data
                result['isolation'] = {'store_data_temporary': True, 'diagnostics_data_temporary': True,
                                       'ui_data_temporary': True, 'worker_data_temporary': True,
                                       'no_store_created_before_temporary_data': True}
                app.report_callback_exception = lambda *error: callback_errors.append(repr(error))
                app.update()
                result['startup_ms'] = round((time.perf_counter() - started) * 1000, 3)
                result['ui_import_ms'] = round(import_ms, 3)
                app.geometry('1440x950')
                app.update()
                result['actual_window'] = [app.winfo_width(), app.winfo_height()]
                result['category_art_sha256'] = {name: hashlib.sha256(
                    (ROOT / 'assets/premium' / asset).read_bytes()).hexdigest()
                    for name, asset in ui.CATEGORY_ASSETS.items()}
                result['category_art_files'] = dict(ui.CATEGORY_ASSETS)
                library_before = copy.deepcopy(app.store.library)
                result['loaded_library_sha256'] = hashlib.sha256(
                    json.dumps(library_before, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
                widget_before = set(descendants(app))
                page_ids = {name: str(page) for name, page in app.pages.items()}
                cards = dict(app.category_buttons)
                categories = list(app.category_buttons)
                assert len(categories) == len(ui.CATEGORY_ASSETS) and len(app.store.library) == len(storage.load_default_library())
                result.update(categories=len(categories), prompts=len(app.store.library))

                first_pages = []
                for page in app.pages:
                    first_pages.append(measure(app, lambda page=page: app.show_page(page)))
                result['first_page_visits'] = distribution(first_pages)
                result['first_page_samples'] = dict(zip(app.pages, first_pages))
                exact = '  Desktop performance fixture, 2026.\nExact spaces.  '
                app.show_page('Criar músicas')
                app.preview.delete('1.0', 'end')
                app.preview.insert('1.0', exact)
                app.update()
                page_times = []
                for _ in range(3):
                    for page in app.pages:
                        page_times.append(measure(app, lambda page=page: app.show_page(page)))
                result['warm_page_switches'] = distribution(page_times)
                app.show_page('Criar músicas')
                assert app.preview.get('1.0', 'end-1c') == exact, 'Tab changes changed the edited prompt.'
                assert {name: str(page) for name, page in app.pages.items()} == page_ids

                counters.clear()
                category_times = [measure(app, lambda category=category: app.select_category(category))
                                  for category in categories]
                result['category_switches'] = distribution(category_times)
                result['category_samples'] = dict(zip(categories, category_times))
                result['category_operation_counts'] = dict(counters)
                before_repeat = dict(counters)
                repeated = [measure(app, lambda: app.select_category(categories[-1])) for _ in range(8)]
                result['same_category'] = distribution(repeated)
                result['same_category_paint_calls'] = counters['card_paint_calls'] - before_repeat.get('card_paint_calls', 0)
                assert all(app.category_buttons[name] is card for name, card in cards.items())

                variations = []
                pool_times = []
                for category in categories:
                    app.select_category(category)
                    app.update()
                    options = [value for value in app.subcategory_menu.cget('values') if value != 'Todas as variações']
                    assert len(app.pool()) == 100
                    if options:
                        app.subcategory.set(options[0])
                        variations.append(measure(app, app.refresh_prompt_choices))
                        assert len(app.pool()) == len(app.prompt_map) == sum(p['category'] == category and p['subcategory'] == options[0] for p in library_before)
                        assert all(prompt['category'] == category and prompt['subcategory'] == options[0]
                                   for prompt in app.pool())
                    started = time.perf_counter()
                    for _ in range(100):
                        app.pool()
                    pool_times.append((time.perf_counter() - started) * 1000)
                result['variation_switches'] = distribution(variations)
                result['pool_100_calls'] = distribution(pool_times)
                result['widgets_added_during_navigation'] = len(set(descendants(app)) - widget_before)
                assert result['widgets_added_during_navigation'] == 0, 'Navigation rebuilt native widgets.'
                assert app.store.library == library_before
                assert bool(app.frequency_hint.winfo_ismapped()) == (app.category.get() == 'Frequências / Ambient')

                # A same-library refresh must invalidate prompt caches, retain
                # IDs and, after optimization, reuse the existing card controls.
                app.select_category(categories[0])
                first = app.pool()[0]
                index = app.store.library.index(first)
                replacement = {**first, 'styles': 'Temporary updated instrumental prompt.'}
                app.store.library[index] = replacement
                refresh_ms = measure(app, app.refresh_library)
                assert app.pool()[0] is replacement
                result['library_refresh_ms'] = round(refresh_ms, 3)
                result['cards_reused_on_library_refresh'] = sum(app.category_buttons[name] is card for name, card in cards.items())
                app.store.library[index] = first
                app.refresh_library()
                app.update()
                assert app.store.library == library_before

                result['limits_ms'] = {'startup': 12000, 'warm_page_p95': 250,
                                       'category_p95': 250, 'variation_p95': 200, 'operation_max': 1500}
                checks = {
                    'startup': result['startup_ms'] <= 12000,
                    'warm_page_p95': result['warm_page_switches']['p95_ms'] <= 250,
                    'category_p95': result['category_switches']['p95_ms'] <= 250,
                    'variation_p95': result['variation_switches']['p95_ms'] <= 200,
                    'operation_max': max(result[key]['max_ms'] for key in ('warm_page_switches', 'category_switches', 'variation_switches')) <= 1500,
                }
                result['limits_passed'] = checks
                result['budget_enforced'] = args.mode == 'verify'
                result['budget_all_passed'] = all(checks.values())
                result['functional_checks_passed'] = True
                if args.mode == 'verify':
                    assert all(checks.values()), checks
                    assert result['same_category_paint_calls'] == 0
                    assert result['cards_reused_on_library_refresh'] == len(cards)
                result['success'] = True
                result['status'] = 'passed' if args.mode == 'verify' else 'observed'
            except BaseException as error:
                result.update(success=False, status='failed', error=f'{type(error).__name__}: {error}',
                              traceback=traceback.format_exc(), callback_errors=list(callback_errors))
                # Preserve the actual measurements and failed limits before the
                # assertion propagates; a failed budget is still useful data.
                publish_report(args.report, result)
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                raise
            finally:
                try:
                    if app is not None:
                        if not app.closing:
                            app.close()
                        app.mainloop()
                        assert not app.worker.thread.is_alive()
                        for name in ('poll_job', 'status_animation_job', 'session_clock_job', 'maximize_job'):
                            assert getattr(app, name) is None
                        result['timers_and_worker_closed'] = True
                except BaseException as error:
                    result.update(success=False, status='failed', cleanup_error=f'{type(error).__name__}: {error}')
                    raise
                finally:
                    logging.shutdown()
                    result['callback_errors'] = list(callback_errors)
                    if callback_errors:
                        result.update(success=False, status='failed', error='Tk callback errors were recorded.')
                    publish_report(args.report, result)
        result['callback_errors'] = callback_errors
        assert not callback_errors, callback_errors
    baseline = ROOT / '.test-data/catalog-studio/performance-before.json'
    if baseline.exists() and args.report.resolve() != baseline.resolve():
        before = json.loads(baseline.read_text(encoding='utf-8'))
        comparison = {}
        for name in ('warm_page_switches', 'category_switches', 'same_category', 'variation_switches', 'pool_100_calls'):
            comparison[name] = {percentile: {'before_ms': before[name][percentile], 'after_ms': result[name][percentile],
                                             'reduction_percent': round(100 * (1 - result[name][percentile] / before[name][percentile]), 1)}
                                for percentile in ('p50_ms', 'p95_ms')}
        result['comparison_to_baseline'] = comparison
    publish_report(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
