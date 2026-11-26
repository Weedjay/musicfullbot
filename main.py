import sys


def _dispose_app(app, timeout=8):
    """Release a partly constructed app after startup or smoke-check failure."""
    if app is None:
        return
    from time import monotonic, sleep
    # Tk.__getattr__ recurses if Tcl initialization itself failed; inspect the
    # instance dictionary while handling that earliest construction stage.
    worker = vars(app).get('worker')
    normal_close = True
    try:
        app.close()
    except Exception:
        normal_close = False
        # A constructor/assertion failure may precede close's UI attributes.
        if worker is not None:
            worker.stop.set()
            worker.submit('close', {})
    def window_exists():
        try:
            return bool(app.winfo_exists())
        except Exception:
            return False
    deadline = monotonic() + timeout
    if normal_close and window_exists() and hasattr(app, 'mainloop'):
        # Tk.update keeps draining events even after destroy(), unlike the
        # normal main loop. Use the latter so pending CTk callbacks cannot run
        # against commands destroyed during finish_close.
        try:
            app.after(round(timeout * 1000), app.quit)
            app.mainloop()
        except Exception:
            pass
    while monotonic() < deadline:
        running = worker is not None and worker.thread.is_alive()
        if not running and not (normal_close and window_exists()):
            break
        try:
            app.update()
        except Exception:
            pass
        sleep(.01)
    if window_exists():
        # A forced partial-startup teardown must not leave Tcl callbacks that
        # refer to commands destroyed with this root (including finish_close).
        try:
            for job in app.tk.splitlist(app.tk.call('after', 'info')):
                # Preserve each command until its owning widget destroys it.
                app.tk.call('after', 'cancel', job)
        except Exception:
            pass
    diagnostics = vars(app).get('diagnostics')
    try:
        if diagnostics is not None:
            diagnostics.close()
    finally:
        try:
            app.destroy()
        except Exception:
            pass
    if worker is not None and worker.thread.is_alive():
        raise RuntimeError('O worker não encerrou dentro do prazo solicitado.')


def self_test(report_path):
    """Exercise the packaged UI/resources in an isolated temporary data folder."""
    from time import perf_counter
    check_started = perf_counter()
    import json
    import tempfile
    from pathlib import Path
    import musicfull.storage as storage
    import musicfull.tasks as tasks
    import musicfull.musicful as musicful
    import musicfull.paths as paths
    result = {'success': False}
    try:
        with tempfile.TemporaryDirectory(prefix='musicfull-exe-check-') as temporary:
            storage.DATA = tasks.DATA = musicful.DATA = Path(temporary)
            import musicfull.ui as ui
            ui.DATA = Path(temporary)
            from musicfull.ui import App
            original_documents = paths.documents_directory
            paths.documents_directory = lambda: Path(temporary) / 'Documents'
            app = None
            try:
                # Keep a reference if __init__ fails after starting its worker.
                app = App.__new__(App)
                App.__init__(app)
                assert app.folder.get() == str(Path(temporary) / 'Documents/MusicFull Bot/songs')
                return _run_self_test_app(app, temporary, report_path, check_started)
            finally:
                try:
                    _dispose_app(app)
                finally:
                    paths.documents_directory = original_documents
    except Exception as error:
        result['error'] = f'{type(error).__name__}: {error}'
    Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['success'] else 1


def _run_self_test_app(app, temporary, report_path, check_started):
    from time import perf_counter
    import json
    import logging
    import threading
    import wave
    from pathlib import Path
    import musicfull.storage as storage
    from musicfull.downloads import validate_audio
    try:
        app.update()
        ui_ready_seconds = perf_counter() - check_started
        defaults = storage.load_default_library()
        assert len(app.store.library) == len(defaults)
        assert 'Diagnóstico' in app.pages
        from musicfull.version import APP_VERSION, BUILD_ID
        diagnosis = Path(temporary) / 'diagnostic-report.txt'
        assert app.export_diagnostic_report(diagnosis) == diagnosis
        report_text = diagnosis.read_text(encoding='utf-8')
        assert APP_VERSION in report_text and BUILD_ID in report_text
        for name in ('assets/musicfull.ico', 'presets.json', 'musicful_selectors.json',
                     'prompt_catalog_v2.json', 'prompt_pack_gym_comedy.json'):
            assert (storage.ROOT / name).is_file(), name
        from musicfull.visual_assets import ASSET_NAMES, CATEGORY_ASSETS, asset_path
        for name in ASSET_NAMES:
            assert asset_path(name).is_file(), name
        assert len(set(CATEGORY_ASSETS.values())) == len(CATEGORY_ASSETS) == 21
        audio = Path(temporary) / 'check.wav'
        with wave.open(str(audio), 'wb') as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            output.writeframes(b'\0' * 16000)
        validate_audio(audio, threading.Event())
        # Initialize CTk before scheduling shutdown, so startup's nested
        # update cannot destroy the window before mainloop is ready.
        app.update()
        assert not hasattr(app, 'banner')
        app.after(1500, app.close)
        app.mainloop()
        assert not app.worker.thread.is_alive()
        assert app.status_animation_job is None
        assert app.session_clock_job is None
        assert (Path(temporary) / 'library.json').exists()
        result = {'success': True, 'version': APP_VERSION, 'build': BUILD_ID,
                  'diagnostics': True, 'diagnostic_export': True,
                  'banner_removed': True,
                  'library': len(defaults), 'prompt_pack': len(defaults), 'categories': len(CATEGORY_ASSETS),
                  'max_prompt_characters': max(len(p['styles']) for p in defaults),
                  'distinct_category_art': len(CATEGORY_ASSETS), 'ffmpeg': True,
                  'ui_ready_seconds': round(ui_ready_seconds, 4),
                  'self_test_seconds': round(perf_counter() - check_started, 4),
                  'distribution': ('onedir' if Path(getattr(sys, '_MEIPASS', '')).name == '_internal'
                                   else 'onefile') if getattr(sys, 'frozen', False) else 'source',
                  'ui_opened_and_closed': True, 'isolated_data': True}
        logging.shutdown()
    except Exception as error:
        result = {'success': False, 'error': f'{type(error).__name__}: {error}'}
    Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['success'] else 1

if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--self-test-report':
        from musicfull.desktop import self_test as desktop_self_test
        raise SystemExit(desktop_self_test(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == '--legacy-self-test-report':
        raise SystemExit(self_test(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == '--self-test-browser-report':
        from musicfull.installation import browser_self_test
        raise SystemExit(browser_self_test(sys.argv[2]))
    else:
        from musicfull.installation import application_session
        with application_session():
            if '--legacy-ui' in sys.argv:
                app = None
                try:
                    from musicfull.ui import App
                    app = App.__new__(App)
                    App.__init__(app)
                    app.mainloop()
                finally:
                    _dispose_app(app)
            else:
                from musicfull.desktop import run, show_startup_error
                try:
                    run()
                except Exception as error:
                    import logging
                    logging.getLogger('musicfull.desktop').exception('Falha não tratada ao iniciar ou executar o aplicativo.')
                    show_startup_error(error)
                    raise SystemExit(1)
