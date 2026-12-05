import os, sys, pathlib, shutil, runpy, webbrowser, threading, time, urllib.request
bundle=pathlib.Path(getattr(sys,'_MEIPASS',pathlib.Path(__file__).parent))
root=pathlib.Path(os.environ.get('LOCALAPPDATA',str(pathlib.Path.home())))/'IronControl'
root.mkdir(parents=True,exist_ok=True)
for name in ('index.html','server.py','update.py'):
    if not (root/name).exists(): shutil.copyfile(bundle/name,root/name)
try:
    runpy.run_path(str(root/'update.py'),run_name='__main__')
except SystemExit: pass
def open_browser():
    for _ in range(50):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8765/api/state',timeout=1): pass
            webbrowser.open('http://localhost:8765')
            return
        except OSError: time.sleep(.3)
threading.Thread(target=open_browser,daemon=True).start()
runpy.run_path(str(root/'server.py'),run_name='__main__')
