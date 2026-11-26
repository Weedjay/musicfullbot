"""Serve the actual desktop frontend with isolated local preview data."""
import argparse
import json
from pathlib import Path
import queue
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--ready-file', type=Path, required=True)
    args = parser.parse_args()
    directory = args.data_dir.resolve()
    if directory == ROOT or not directory.is_relative_to(ROOT / '.test-data'):
        raise ValueError('Preview data must be isolated below the workspace .test-data directory.')
    import musicfull.storage as storage
    import musicfull.tasks as tasks
    import musicfull.musicful as musicful
    import musicfull.browser as browser
    import musicfull.paths as paths
    storage.DATA = tasks.DATA = musicful.DATA = browser.DATA = directory
    paths.documents_directory = lambda: directory / 'Documents'
    from musicfull.desktop_bridge import DesktopBridge, BridgeServer
    from musicfull.diagnostics import DiagnosticLog
    diagnostics = DiagnosticLog(directory)
    store = storage.Store()
    events = queue.Queue()
    worker = tasks.Worker(events)
    bridge = DesktopBridge(store, worker, events, diagnostics, allow_generation=False)
    server = BridgeServer(bridge).start(port=args.port)
    args.ready_file.parent.mkdir(parents=True, exist_ok=True)
    args.ready_file.write_text(json.dumps({'url':server.launch_url,'pid':__import__('os').getpid(),
        'isolated_data':str(directory),'same_desktop_assets':True},ensure_ascii=False),encoding='utf-8')
    print('MusicFull desktop frontend is serving on port '+str(args.port),flush=True)
    try:
        while True:
            time.sleep(.25)
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop.set()
        worker.submit('close', {})
        worker.thread.join(12)
        bridge.drain_events()
        store.save()
        server.close()
        diagnostics.close()


if __name__ == '__main__':
    main()
