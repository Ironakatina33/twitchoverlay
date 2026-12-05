from pathlib import Path
from urllib.request import urlopen
import tempfile, os
root=Path(__file__).resolve().parent
base='https://raw.githubusercontent.com/Ironakatina33/twitchoverlay/main/v2/'
files=('index.html','server.py','update.py','Lancer-IronControl.bat')
try:
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged=Path(tmp)
        for name in files:
            with urlopen(base+name,timeout=10) as response:
                data=response.read(2000001)
            if not data or len(data)>2000000: raise ValueError(name)
            if name.endswith('.py'): compile(data,name,'exec')
            (staged/name).write_bytes(data)
        for name in files:
            if not (root/name).exists() or (root/name).read_bytes()!=(staged/name).read_bytes():
                os.replace(staged/name,root/name)
    print('IronControl : version GitHub synchronisee.')
except Exception as exc:
    print('Mise a jour indisponible :',exc)
    raise SystemExit(1)
