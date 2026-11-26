"""Opt-in real two-track UI test using the local Brave profile, isolated ledgers.

Run with --generate. Uses Musicful credits, never retries a submitted generation.
Existing successful results in the chosen test folder prevent another test run.
"""
import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--folder', default='.test-data/live-simple')
    args = parser.parse_args()
    if not args.generate:
        parser.error('Use --generate para autorizar o teste real de duas faixas.')
    root = Path(args.folder).resolve()
    root.mkdir(parents=True, exist_ok=True)
    report = root / 'report.json'
    if report.exists() and json.loads(report.read_text(encoding='utf-8')).get('success'):
        print('Teste já concluído. Nenhuma geração enviada. Resultado:', report)
        return
    # Import first so browser.DATA remains the normal local Brave profile.
    # No sessions are copied. Only test ledgers/library/history are isolated.
    import musicfull.storage as storage
    import musicfull.tasks as tasks
    import musicfull.musicful as musicful
    storage.DATA = tasks.DATA = musicful.DATA = root / 'data'
    from musicfull.ui import App, messagebox
    failures = []
    messagebox.showerror = lambda title, text: failures.append(str(text))
    app = App()
    app.title('MusicFull Bot — validação Simple / Instrumental')
    output = root / 'mp3'
    output.mkdir(exist_ok=True)
    app.folder.set(str(output))
    app.set_quantity(2)
    app.select_category('Lo-Fi')
    for label, prompt in app.prompt_map.items():
        if prompt['name'] == 'Cozy Vinyl Night':
            app.prompt_menu.set(label)
            app.preview_prompt()
            break
    started = time.monotonic()
    stage = 'connect'
    last_status = None

    def watch():
        nonlocal stage, last_status
        status = app.status.cget('text')
        if status != last_status:
            print(status, flush=True)
            last_status = status
        if time.monotonic() - started > 900:
            failures.append('Teste excedeu 15 minutos. Registros preservados para retomada.')
        if failures and not app.busy:
            finish(False)
            return
        if stage == 'connect' and not app.busy:
            stage = 'run'
            app.start()
        elif stage == 'run' and not app.busy:
            files = sorted(output.glob('*.mp3'))
            success = len(files) == 2 and status.startswith('Concluído:')
            finish(success)
            return
        if failures:
            app.close()
            return
        app.after(300, watch)

    def finish(success):
        data = {'success': success, 'files': [str(p) for p in sorted(output.glob('*.mp3'))],
                'metrics': {k: v.cget('text') for k, v in app.metric_values.items()},
                'status': app.status.cget('text'), 'errors': failures,
                'seconds': round(time.monotonic() - started, 1)}
        report.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(data, ensure_ascii=False), flush=True)
        # Leave the verified completion briefly available for visual inspection.
        app.after(10000, app.close)

    app.after(500, app.connect)
    app.after(1500, watch)
    app.mainloop()
    logging.shutdown()
    if not report.exists() or not json.loads(report.read_text(encoding='utf-8'))['success']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
