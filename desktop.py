"""Isolated desktop entry point. Only compiled assets and a native JS bridge."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import logging
import secrets
import threading
from urllib.parse import unquote, urlsplit
from backend.storage import ROOT, DB, InstanceLock
from backend.bridge import Bridge

class Assets(SimpleHTTPRequestHandler):
    def do_GET(self):
        origin = f'http://127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != origin.removeprefix('http://'):
            self.send_error(403)
            return
        if self.headers.get('Origin') not in (None, origin):
            self.send_error(403)
            return
        path = unquote(urlsplit(self.path).path)
        prefix = '/' + self.server.asset_token + '/'
        if not path.startswith(prefix):
            self.send_error(404)
            return
        relative = path[len(prefix):] or 'index.html'
        target = (Path(self.directory) / relative).resolve()
        if not target.is_relative_to(Path(self.directory).resolve()) or not target.is_file():
            self.send_error(404)
            return
        self.path = '/' + relative
        super().do_GET()

    def do_HEAD(self):
        self.send_error(405)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "frame-ancestors 'none'")
        super().end_headers()

    def log_message(self, *_):
        pass

def start_assets():
    dist = ROOT / 'frontend' / 'dist'
    if not (dist / 'index.html').is_file():
        raise FileNotFoundError('Production build не найден. Выполните сборку frontend.')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Assets, directory=str(dist)))
    server.asset_token = secrets.token_urlsafe(24)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}/{server.asset_token}/index.html'
    return server, url

def main(smoke=False, qa_db=None, smoke_screen=False, smoke_close=False, smoke_workspace=False, smoke_models=False, smoke_visual=False):
    import webview
    smoke = smoke or smoke_screen or smoke_close or smoke_workspace or smoke_models or smoke_visual
    if smoke:
        if qa_db is None:
            raise ValueError('Для native smoke укажите --qa-db с отдельной базой в evidence.')
        qa_db = Path(qa_db).resolve()
        if not qa_db.is_relative_to((ROOT / 'evidence').resolve()) or qa_db.suffix != '.sqlite3' or not qa_db.is_file():
            raise ValueError('QA-база должна существовать внутри evidence и иметь расширение .sqlite3.')
    elif qa_db is not None:
        raise ValueError('--qa-db разрешён только вместе с --smoke.')
    db_path = qa_db if smoke else DB
    if smoke:
        from backend import model_paths
        model_paths.CONFIG=qa_db.parent/'models.json'
    logging.basicConfig(filename=ROOT / 'logs' / 'desktop.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    with InstanceLock(db_path):
        if not smoke:
            from backend.storage import initialize
            initialize()
        api = Bridge(db_path)
        server, url = start_assets()
        webview.settings['ALLOW_DOWNLOADS'] = False
        webview.settings['ALLOW_FILE_URLS'] = False
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
        window = webview.create_window('Voxen · QA' if smoke else 'Voxen', url, js_api=api,
                                       width=1200, height=900, min_size=(680, 540), background_color='#0c0c0c')
        screen = api._attach_window(window)

        def guard_navigation():
            # Window chrome is part of this UI too; no OS-wide theme changes.
            from backend.windows_identity import apply_window
            apply_window(window)
            try:
                import ctypes
                from ctypes import wintypes
                set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
                set_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
                hwnd = window.native.Handle.ToInt64()
                for attribute, value in ((20, 1), (35, 0x101010), (36, 0xF5F5F5)):
                    color = ctypes.c_int(value)
                    set_attribute(hwnd, attribute, ctypes.byref(color), ctypes.sizeof(color))
            except (AttributeError, OSError):
                logging.info('Native dark title bar is unavailable on this Windows version')
            # EdgeChromium-only entry point. Block navigation BEFORE bridge injection.
            def navigating(sender, args):
                if str(args.Uri).split('#')[0] != url:
                    args.Cancel = True
            def popup(sender, args):
                args.Handled = True
            window.native.webview.NavigationStarting += navigating
            def initialized(sender, args):
                if args.IsSuccess:
                    sender.CoreWebView2.Settings.AreDevToolsEnabled = False
                    sender.CoreWebView2.Settings.AreDefaultContextMenusEnabled = False
                    sender.CoreWebView2.NewWindowRequested += popup
            window.native.webview.CoreWebView2InitializationCompleted += initialized
            screen.initialize()
            from backend.preferences import apply_window
            apply_window(window,api._store,screen)
        window.events.before_show += guard_navigation
        closing = threading.Event()

        def finish_before_close():
            manager = api._models
            if manager:
                manager.close()
            engine = api._interview
            workspace = api._workspace
            if (engine is None or not engine.active) and not screen.active and not (workspace and workspace.active) and not (manager and manager.active):
                screen.shutdown()
                return True
            if not closing.is_set():
                closing.set()
                if engine is not None and engine.active:
                    engine.finish()
                if workspace and workspace.active:workspace.stop({})
                screen.shutdown()
                def wait_for_workers():
                    # Keep the responsive window alive until audio and the current
                    # network request finish; never kill a writer mid-transaction.
                    import time
                    while (engine is not None and engine.active) or screen.active or (workspace and workspace.active) or (manager and manager.active):
                        time.sleep(.1)
                    window.destroy()
                threading.Thread(target=wait_for_workers, name='VoxenDesktopClose', daemon=True).start()
            return False

        window.events.closing += finish_before_close
        try:
            if smoke:
                if smoke_visual:
                    from tests.native_visual import exercise
                elif smoke_models:
                    from tests.native_models import exercise
                elif smoke_workspace:
                    from tests.native_workspace import exercise
                elif smoke_close:
                    from tests.native_close import exercise
                elif smoke_screen:
                    from tests.native_screen import exercise
                else:
                    from tests.native_smoke import exercise
                smoke_result = {}
                folder = qa_db.parent / ('native-visual' if smoke_visual else 'native-models' if smoke_models else 'native-workspace' if smoke_workspace else 'native-close' if smoke_close else 'native-screen' if smoke_screen else 'native-smoke')
                webview.start(exercise, (window, url, api, folder, smoke_result),
                              gui='edgechromium', debug=False, private_mode=True, icon=str(ROOT/'voxen.ico'))
                if not smoke_result.get('ok'):
                    raise RuntimeError('Native smoke завершился с ошибкой; см. native-smoke.json в каталоге QA-прогона.')
            else:
                webview.start(gui='edgechromium', debug=False, private_mode=True, icon=str(ROOT/'voxen.ico'))
        finally:
            if api._models:
                api._models.close()
            screen.shutdown()
            from backend import services
            import sys
            if 'retrieval_local' in sys.modules:sys.modules['retrieval_local']._stop_reranker()
            services.stop()
            from backend.processes import close
            close()
            if api._interview is not None and not api._interview.active:
                api._interview.dispose()
            server.shutdown()
            server.server_close()

if __name__ == '__main__':
    import argparse
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--smoke-screen', action='store_true')
    parser.add_argument('--smoke-close', action='store_true')
    parser.add_argument('--smoke-workspace', action='store_true')
    parser.add_argument('--smoke-models', action='store_true')
    parser.add_argument('--smoke-visual', action='store_true')
    parser.add_argument('--qa-db', type=Path)
    args = parser.parse_args()
    try:
        main(args.smoke, args.qa_db, args.smoke_screen, args.smoke_close, args.smoke_workspace, args.smoke_models, args.smoke_visual)
    except Exception as exc:
        logging.exception('Desktop startup failed')
        if args.smoke or args.smoke_screen or args.smoke_close or args.smoke_workspace or args.smoke_models or args.smoke_visual:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), 'Voxen · Ошибка запуска', 0x10)
        sys.exit(1)
