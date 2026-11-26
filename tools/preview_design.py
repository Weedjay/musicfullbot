"""Open an isolated design preview; no browser connection or generation."""
import logging
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import musicfull.storage as storage
import musicfull.tasks as tasks
import musicfull.musicful as musicful

with tempfile.TemporaryDirectory(prefix='musicfull-premium-preview-') as directory:
    storage.DATA = tasks.DATA = musicful.DATA = Path(directory)
    from musicfull.ui import App
    app = App()
    app.title('MusicFull Bot — Prévia isolada')
    try:
        app.update()
        app.after(600000, app.close)
        app.mainloop()
    finally:
        logging.shutdown()
