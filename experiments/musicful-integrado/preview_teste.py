"""Preview the same trial frontend; native Musicful is available in the desktop."""
import json
from pathlib import Path
import queue
import time

from musicfull.desktop import isolated_data
from musicfull.desktop_bridge import DesktopBridge, BridgeServer
from musicfull.diagnostics import DiagnosticLog
from musicfull.storage import Store
from musicfull.tasks import Worker

ROOT = Path(__file__).resolve().parent
if __name__ == '__main__':
    with isolated_data(ROOT/'.test-data/preview'):
        diagnostics = DiagnosticLog(ROOT/'.test-data/preview')
        store, events = Store(), queue.Queue()
        worker = Worker(events)
        bridge = DesktopBridge(store, worker, events, diagnostics, allow_generation=False)
        server = BridgeServer(bridge).start(port=8766)
        (ROOT/'.test-data').mkdir(exist_ok=True)
        (ROOT/'.test-data/preview-ready.json').write_text(json.dumps({'url': server.launch_url}),encoding='utf-8')
        print('Trial frontend on port 8766',flush=True)
        try:
            while True:
                time.sleep(.25)
        except KeyboardInterrupt:
            pass
        finally:
            worker.stop.set(); worker.submit('close',{}); worker.thread.join(12)
            bridge.drain_events(); store.save(); server.close(); diagnostics.close()
