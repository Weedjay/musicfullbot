"""Open and close the real interface using isolated workspace data."""
import sys
import tempfile
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import musicfull.storage as storage
import musicfull.tasks as tasks

with tempfile.TemporaryDirectory(prefix='musicfull-ui-') as temporary:
    storage.DATA = tasks.DATA = Path(temporary)
    from musicfull.ui import App
    app = App()
    try:
        assert len(app.store.library) == len(storage.load_default_library())
        app.update()
        app.after(120000 if '--preview' in sys.argv else 1200, app.close)
        app.mainloop()
    finally:
        logging.shutdown()
    assert (Path(temporary) / 'library.json').exists()
    print(f'Interface abriu, carregou {len(app.store.library)} prompts, persistiu os dados e encerrou o worker.')
