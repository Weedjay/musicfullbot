"""One short instrumented full-desktop soak; runtime sources remain unchanged."""
import argparse
import ctypes
from ctypes import wintypes
import gc
import json
from pathlib import Path
import sys
import tracemalloc
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import customtkinter as ctk
from tools import check_desktop_soak as soak


def live_resources(controller):
    app = controller.app
    canvas_count = canvas_items = 0
    pending = [app]
    while pending:
        widget = pending.pop()
        pending.extend(widget.winfo_children())
        if widget.winfo_class() == 'Canvas':
            canvas_count += 1
            canvas_items += len(widget.find_all())
    resources = {'tk_fonts': len(app.tk.splitlist(app.tk.call('font', 'names'))),
                 'tk_commands': len(app.tk.splitlist(app.tk.call('info', 'commands'))),
                 'tk_images': len(app.tk.splitlist(app.tk.call('image', 'names'))),
                 'canvases': canvas_count, 'canvas_items': canvas_items,
                 'scaling_window_keys': len(ctk.ScalingTracker.window_widgets_dict),
                 'scaling_dpi_keys': len(ctk.ScalingTracker.window_dpi_scaling_dict),
                 **controller.memory.sample()}
    if sys.platform == 'win32':
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel.GetCurrentProcess.argtypes, kernel.GetCurrentProcess.restype = [], wintypes.HANDLE
        user.GetGuiResources.argtypes, user.GetGuiResources.restype = [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD
        handle = kernel.GetCurrentProcess()
        resources.update(gdi_objects=int(user.GetGuiResources(handle, 0)),
                         user_objects=int(user.GetGuiResources(handle, 1)))
    resources['traced_current_bytes'], resources['traced_peak_bytes'] = tracemalloc.get_traced_memory()
    return resources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=90)
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/catalog-studio/full-memory-attribution.json')
    args = parser.parse_args()
    original_begin, original_finish = soak.DesktopSoak.begin_measurement, soak.DesktopSoak.finish

    def begin(controller):
        tracemalloc.start(6)
        original_begin(controller)
        controller.result['memory_attribution'] = {
            'traceback_frames': 6, 'started_after_warmup': True,
            'runtime_monkeypatched': False,
            'baseline': live_resources(controller),
            'notes': ['Tracemalloc itself consumes native memory and changes timing.',
                      'The original soak supplies the isolated data and browser guards.',
                      'Only the QA begin/finish methods are wrapped; no runtime implementation changes.']}
        controller._qa_initial_snapshot = tracemalloc.take_snapshot()

    def finish(controller, reason):
        if controller.finished:
            return
        initial = getattr(controller, '_qa_initial_snapshot', None)
        if initial is None:
            return original_finish(controller, reason)
        controller.close_menus()
        attribution = controller.result['memory_attribution']
        attribution['before_gc'] = live_resources(controller)
        original_finish(controller, reason)  # Original GC and normal shutdown schedule.
        attribution['after_gc'] = live_resources(controller)
        final = tracemalloc.take_snapshot()
        changes = final.compare_to(initial, 'lineno')
        attribution['retained_top_30_lines'] = [
            {'traceback': str(item.traceback), 'size_diff': item.size_diff, 'count_diff': item.count_diff}
            for item in changes[:30]]
        attribution['total_traced_size_diff'] = sum(item.size_diff for item in changes)
        attribution['total_traced_count_diff'] = sum(item.count_diff for item in changes)
        attribution['resource_deltas_after_gc'] = {
            key: attribution['after_gc'][key] - value
            for key, value in attribution['baseline'].items()
            if isinstance(value, (int, float)) and isinstance(attribution['after_gc'].get(key), (int, float))}
        soak.write_report(controller.report, controller.result)

    try:
        with patch.object(soak.DesktopSoak, 'begin_measurement', begin), \
                patch.object(soak.DesktopSoak, 'finish', finish):
            result = soak.run(args.seconds, args.report)
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
    print(json.dumps({'success': result['success'], 'status': result['status'],
                      'measured_seconds': result.get('measured_seconds'),
                      'operations': sum(result.get('operation_counts', {}).get('measured', {}).values()),
                      'memory_attribution': result.get('memory_attribution')}, ensure_ascii=False, indent=2), flush=True)
    return 0 if result['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
