"""Attribute popup allocation with weakrefs, Tcl counters and tracemalloc.

This is an isolated selector, without App, Store, Musicful, images or Chrome.
Native working set includes the allocation tracer and is not a leak verdict.
"""
import argparse
import gc
import json
from pathlib import Path
import sys
import time
import tracemalloc
import weakref

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import customtkinter as ctk
from musicfull.selectors import SearchableOptionMenu
from musicfull.theme import apply_theme
from tools.check_desktop_soak import MemorySampler, widget_count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles', type=int, default=100)
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/catalog-studio/popup-memory.json')
    args = parser.parse_args()
    if not 1 <= args.cycles <= 1000:
        raise ValueError('Use de 1 a 1000 ciclos.')
    apply_theme()
    root = ctk.CTk()
    root.geometry('900x540')
    errors = []
    root.report_callback_exception = lambda *error: errors.append(repr(error))
    picker = SearchableOptionMenu(root, values=[f'Opção {index:04d} · Natal Lo-Fi' for index in range(2800)], height=38)
    picker.pack(fill='x', padx=25, pady=30)
    root.update()
    refs = {'popup': [], 'list': [], 'row_font': [], 'sub_font': []}
    sampler = MemorySampler()
    started = time.perf_counter()
    result = {'success': False, 'cycles': args.cycles, 'scenario': 'isolated_searchable_popup',
              'musicful_access': False, 'app_or_store_created': False,
              'native_memory_includes_tracemalloc': True, 'samples': []}

    def cycle(number, tracked):
        picker._open_dropdown_menu()
        root.update()
        if tracked:
            refs['popup'].append(weakref.ref(picker._popup))
            refs['list'].append(weakref.ref(picker._option_list))
            refs['row_font'].append(weakref.ref(picker._option_list._row_font))
            refs['sub_font'].append(weakref.ref(picker._option_list._sub_font))
        picker._search_entry.insert(0, f'{number % 2800:04d}')
        picker._filter_options()
        root.update()
        picker.close_dropdown()
        root.update()

    def sample(phase, number):
        data = {'phase': phase, 'cycle': number, 'seconds': round(time.perf_counter() - started, 4),
                'widgets': widget_count(root),
                'tk_fonts': len(root.tk.splitlist(root.tk.call('font', 'names'))),
                'tk_commands': len(root.tk.splitlist(root.tk.call('info', 'commands'))),
                'tk_images': len(root.tk.splitlist(root.tk.call('image', 'names'))),
                'tk_after': len(root.tk.splitlist(root.tk.call('after', 'info'))),
                'live_weakrefs': {name: sum(reference() is not None for reference in group) for name, group in refs.items()},
                'gc_counts': list(gc.get_count()), **sampler.sample()}
        for name, tracker, field in (('appearance_callbacks', 'AppearanceModeTracker', 'callback_list'),
                                     ('scaling_callbacks', 'ScalingTracker', 'window_widgets_dict')):
            value = getattr(getattr(ctk, tracker, None), field, None)
            data[name] = sum(len(callbacks) for callbacks in value.values()) if isinstance(value, dict) else len(value) if value is not None else None
        tracker = ctk.ScalingTracker
        data['scaling_window_keys'] = len(tracker.window_widgets_dict)
        data['scaling_dpi_keys'] = len(tracker.window_dpi_scaling_dict)
        if tracemalloc.is_tracing():
            data['traced_current_bytes'], data['traced_peak_bytes'] = tracemalloc.get_traced_memory()
        result['samples'].append(data)
        print(json.dumps(data, ensure_ascii=False), flush=True)
        return data

    try:
        for number in range(5):
            cycle(number, False)
        gc.collect()
        root.update_idletasks()
        tracemalloc.start(8)
        before = tracemalloc.take_snapshot()
        baseline = sample('baseline', 0)
        for number in range(args.cycles):
            cycle(number, True)
            if (number + 1) % 25 == 0:
                sample('measuring', number + 1)
        raw = sample('before_gc', args.cycles)
        result['collected_objects'] = gc.collect()
        root.update_idletasks()
        after = sample('after_gc', args.cycles)
        final = tracemalloc.take_snapshot()
        result['retained_top_lines'] = [
            {'traceback': str(stat.traceback), 'size_diff': stat.size_diff, 'count_diff': stat.count_diff}
            for stat in final.compare_to(before, 'lineno')[:25]]
        result['delta'] = {key: {'before_gc': raw[key] - baseline[key], 'after_gc': after[key] - baseline[key]}
                           for key in ('widgets', 'tk_fonts', 'tk_commands', 'tk_images', 'scaling_window_keys',
                                       'scaling_dpi_keys', 'traced_current_bytes')}
        result['callback_errors'] = errors
        result['success'] = not errors and after['widgets'] == baseline['widgets']
        result['notes'] = ['Weak references distinguish still-live Python popup/font objects from reserved heap.',
                           'Tcl fonts, commands and tracker callbacks are additional live-resource counters.',
                           'Working set under tracemalloc is not directly comparable with the uninstrumented soak.']
    finally:
        picker.close_dropdown()
        root.destroy()
        if tracemalloc.is_tracing():
            tracemalloc.stop()
    result['elapsed_seconds'] = round(time.perf_counter() - started, 4)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'success': result['success'], 'seconds': result['elapsed_seconds'],
                      'collected_objects': result['collected_objects'], 'delta': result['delta']}, indent=2))


if __name__ == '__main__':
    main()
