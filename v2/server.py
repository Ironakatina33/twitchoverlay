from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import json, secrets, threading, hmac, time, socket
ROOT=Path(__file__).resolve().parent
KEYFILE=ROOT/'.iron-key'
if not KEYFILE.exists(): KEYFILE.write_text(secrets.token_urlsafe(24))
KEY=KEYFILE.read_text().strip()
STATEFILE=ROOT/'.iron-state.json'
state={'scene':'intro','game':'','clips':[],'channels':[],'clip':0,'event':None}
try: state.update(json.loads(STATEFILE.read_text()))
except (OSError,ValueError): pass
lock=threading.Lock()
class Handler(BaseHTTPRequestHandler):
    def send_data(self,data,kind='application/json',code=200):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def do_GET(self):
        path=self.path.split('?')[0]
        if path=='/api/state':
            with lock: self.send_data(state)
        elif path in ('/','/index.html'):
            self.send_data((ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        else: self.send_data({'error':'Not found'},code=404)
    def do_POST(self):
        if self.path!='/api/state': return self.send_data({},code=404)
        if not hmac.compare_digest(self.headers.get('X-Iron-Key',''),KEY): return self.send_data({'error':'Unauthorized'},code=403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768: raise ValueError()
            p=json.loads(self.rfile.read(n))
            if not isinstance(p,dict): raise ValueError()
            for k,v in p.items():
                if k=='scene' and v in ('intro','chat','game','pause','clips','end','black'): continue
                if k=='game' and isinstance(v,str) and len(v)<=200: continue
                if k in ('clips','channels') and isinstance(v,list) and len(v)<=100 and all(isinstance(x,str) and len(x)<=1000 for x in v): continue
                if k=='clip' and type(v)==int and 0<=v<1000000: continue
                if k=='event' and isinstance(v,dict) and isinstance(v.get('text'),str) and len(v['text'])<=300: p[k]={'text':v['text'],'time':int(time.time()*1000)};continue
                raise ValueError()
            with lock:
                state.update(p)
                STATEFILE.write_text(json.dumps(state,ensure_ascii=False))
                self.send_data(state)
        except (ValueError,TypeError,KeyError): self.send_data({'error':'Invalid request'},code=400)
if __name__=='__main__':
    print('IronControl — http://localhost:8765')
    print('Clé de la régie : '+KEY)
    try:
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('192.0.2.1',80));print('TV / mobile : http://'+s.getsockname()[0]+':8765');s.close()
    except OSError: pass
    print('Réseau privé uniquement. Ne pas ouvrir le port sur Internet.')
    ThreadingHTTPServer(('0.0.0.0',8765),Handler).serve_forever()
