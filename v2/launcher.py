import os, sys, pathlib, shutil, webbrowser, threading, time, urllib.request
import http.server, json, secrets, hmac, socket, tempfile, traceback
import encodings, mimetypes, ssl
root=pathlib.Path(os.environ.get('LOCALAPPDATA',str(pathlib.Path.home())))/'IronControl'
def execute(name):
    path=root/name
    exec(compile(path.read_bytes(),str(path),'exec'),{'__name__':'__main__','__file__':str(path)})
def main():
    root.mkdir(parents=True,exist_ok=True)
    bundle=pathlib.Path(getattr(sys,'_MEIPASS',pathlib.Path(__file__).parent))
    for name in ('index.html','server.py','update.py'):
        if not (root/name).exists(): shutil.copyfile(bundle/name,root/name)
    if not os.environ.get('IRONCONTROL_OFFLINE'):
        try: execute('update.py')
        except (Exception,SystemExit) as exc: print('Mise a jour ignoree:',exc)
    def open_browser():
        for _ in range(50):
            try:
                with urllib.request.urlopen('http://127.0.0.1:8765/api/state',timeout=1): pass
                webbrowser.open('http://localhost:8765')
                return
            except OSError: time.sleep(.3)
    threading.Thread(target=open_browser,daemon=True).start()
    execute('server.py')
if __name__=='__main__':
    try: main()
    except Exception:
        error=traceback.format_exc()
        print(error)
        try:
            root.mkdir(parents=True,exist_ok=True)
            (root/'startup-error.log').write_text(error,encoding='utf-8')
        except OSError: pass
        try: input('Erreur de demarrage. Appuyez sur Entree pour fermer.')
        except EOFError: pass
