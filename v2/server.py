from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import json, secrets, threading, hmac, time, socket, hashlib, base64, struct, ssl
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlsplit
ROOT=Path(__file__).resolve().parent
KEYFILE=ROOT/'.iron-key'
try: KEY=KEYFILE.read_text().strip()
except OSError: KEY=''
if len(KEY)!=4 or not KEY.isascii() or not KEY.isdigit():
    KEY=str(1000+secrets.randbelow(9000))
    KEYFILE.write_text(KEY,encoding='utf-8')
attempts={}
auth_lock=threading.Lock()
def authorize(ip,provided):
    now=time.monotonic()
    with auth_lock:
        for addr,entry in list(attempts.items()):
            if now>=entry[1]: attempts.pop(addr,None)
        count,until=attempts.get(ip,(0,now+60))
        if count>=5: return 429
        if not hmac.compare_digest(provided.encode('utf-8'),KEY.encode('ascii')):
            attempts[ip]=(count+1,until)
            return 403
        attempts.pop(ip,None)
        return 200
STATEFILE=ROOT/'.iron-state.json'
SCENES=('intro','chat','game','gamechat','react','pause','clips','end','black')
TV_MODES=('auto','identity','game','clips','end','black')
state={'scene':'intro','game':'','clips':[],'channels':[],'clip':0,'event':None,'tv':'auto','tvclip':0,'name':'IRONAKATINA','tagline':'Le signal t’appartient','accent':'#70acff','countdown':0,'alerts':True,'tvfx':True,'history':[],'twitch':{},'obs':{},'sceneMap':{},'mic':'','camera':'','clock':True,'autoClips':True}
CONFIGFILE=ROOT/'.iron-integrations.json'
config={'obsPort':4455,'obsPassword':'','clientId':'','token':'','channel':'ironakatina'}
try: config.update(json.loads(CONFIGFILE.read_text()))
except (OSError,ValueError): pass
config_lock=threading.Lock()
def lan_address():
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sk:
            sk.connect(('192.0.2.1',80));return sk.getsockname()[0]
    except OSError: return 'localhost'
def persist():
    tmp=STATEFILE.with_suffix('.tmp')
    tmp.write_text(json.dumps({k:v for k,v in state.items() if k not in ('obs','twitch','event','messages')},ensure_ascii=False),encoding='utf-8')
    tmp.replace(STATEFILE)
def event(text,kind='info'):
    item={'text':text[:300],'kind':kind,'time':int(time.time()*1000)}
    state['event']=item
    state['history']=(state.get('history',[])+[item])[-40:]

try: state.update(json.loads(STATEFILE.read_text()))
except (OSError,ValueError): pass
state['obs']={};state['twitch']={};state['event']=None
lock=threading.Lock()
# Minimal RFC6455 client, restricted to configured OBS loopback and Twitch official host.
class WS:
    def __init__(self,host,port,path='/',secure=False):
        self.sk=socket.create_connection((host,port),timeout=7)
        if secure: self.sk=ssl.create_default_context().wrap_socket(self.sk,server_hostname=host)
        self.sk.settimeout(8);self.buf=b''
        key=base64.b64encode(secrets.token_bytes(16)).decode()
        self.sk.sendall(('GET '+path+' HTTP/1.1\r\nHost: '+host+':'+str(port)+'\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: '+key+'\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        while b'\r\n\r\n' not in self.buf:
            data=self.sk.recv(4096)
            if not data or len(self.buf)>32768: raise OSError('WebSocket handshake')
            self.buf+=data
        headers,self.buf=self.buf.split(b'\r\n\r\n',1)
        expected=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        if b' 101 ' not in headers.split(b'\r\n')[0] or expected.encode() not in headers: raise OSError('WebSocket refusé')
    def close(self): self.sk.close()
    def read(self,n):
        while len(self.buf)<n:
            part=self.sk.recv(max(4096,n-len(self.buf)))
            if not part: raise OSError('Connexion fermée')
            self.buf+=part
        out,self.buf=self.buf[:n],self.buf[n:];return out
    def send(self,data,opcode=1):
        if not isinstance(data,bytes): data=json.dumps(data).encode()
        n=len(data);key=secrets.token_bytes(4)
        head=bytes([128|opcode,128|n]) if n<126 else bytes([128|opcode,254])+struct.pack('!H',n) if n<65536 else bytes([128|opcode,255])+struct.pack('!Q',n)
        self.sk.sendall(head+key+bytes(x^key[i%4] for i,x in enumerate(data)))
    def recv(self):
        parts=[]
        while True:
            a,b=self.read(2);n=b&127
            if n==126:n=struct.unpack('!H',self.read(2))[0]
            elif n==127:n=struct.unpack('!Q',self.read(8))[0]
            if n>4000000:raise OSError('Message trop long')
            mask=self.read(4) if b&128 else None
            data=self.read(n)
            if mask:data=bytes(x^mask[i%4] for i,x in enumerate(data))
            op=a&15
            if op==8:raise OSError('Connexion fermée')
            if op==9:self.send(data,10);continue
            if op==10:continue
            parts.append(data)
            if a&128:return json.loads(b''.join(parts))
def obs_request(kind,data=None):
    with config_lock: port=config['obsPort'];password=config['obsPassword']
    ws=WS('127.0.0.1',port)
    try:
        hello=ws.recv()
        if hello.get('op')!=0:raise OSError('OBS Hello absent')
        ident={'rpcVersion':1,'eventSubscriptions':0}
        auth=hello['d'].get('authentication')
        if auth:
            secret=base64.b64encode(hashlib.sha256((password+auth['salt']).encode()).digest()).decode()
            ident['authentication']=base64.b64encode(hashlib.sha256((secret+auth['challenge']).encode()).digest()).decode()
        ws.send({'op':1,'d':ident})
        if ws.recv().get('op')!=2:raise OSError('Authentification OBS refusée')
        rid=secrets.token_hex(8)
        ws.send({'op':6,'d':{'requestType':kind,'requestId':rid,'requestData':data or {}}})
        for _ in range(20):
            msg=ws.recv()
            if msg.get('op')==7 and msg['d'].get('requestId')==rid:
                d=msg['d']
                if not d['requestStatus']['result']:raise OSError(d['requestStatus'].get('comment','Commande OBS refusée'))
                return d.get('responseData',{})
        raise OSError('Pas de réponse OBS')
    finally: ws.close()
def obs_action(p):
    op=p.get('action')
    if op=='inspect':
        scenes=obs_request('GetSceneList')
        inputs=obs_request('GetInputList')
        result={'connected':True,'scenes':[x['sceneName'] for x in scenes.get('scenes',[])],'inputs':[x['inputName'] for x in inputs.get('inputs',[])],'current':scenes.get('currentProgramSceneName','')}
        with lock:state['obs']=result
        return result
    if op=='scene':
        name=str(p.get('name',''))[:200]
        result=obs_request('SetCurrentProgramScene',{'sceneName':name})
        with lock:state.setdefault('obs',{})['current']=name
        return result
    if op=='mute':return obs_request('ToggleInputMute',{'inputName':str(p.get('name',''))[:200]})
    if op=='camera':
        name=str(p.get('name',''))[:200];scene=obs_request('GetCurrentProgramScene')['currentProgramSceneName']
        item=obs_request('GetSceneItemId',{'sceneName':scene,'sourceName':name})['sceneItemId']
        enabled=obs_request('GetSceneItemEnabled',{'sceneName':scene,'sceneItemId':item})['sceneItemEnabled']
        return obs_request('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':item,'sceneItemEnabled':not enabled})
    raise ValueError('Action OBS inconnue')
def helix(path,params=None,body=None):
    with config_lock:cid=config['clientId'];token=config['token']
    if not cid or not token:raise ValueError('Identifiants Twitch absents')
    url='https://api.twitch.tv/helix/'+path
    if params:url+='?'+urlencode(params,doseq=True)
    req=Request(url,data=json.dumps(body).encode() if body is not None else None,headers={'Client-Id':cid,'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urlopen(req,timeout=10) as response:return json.load(response)
def twitch_refresh():
    with config_lock:channel=config['channel']
    user=helix('users',{'login':channel})['data'][0];uid=user['id']
    streams=helix('streams',{'user_id':uid})['data'];live=streams[0] if streams else {}
    clips=helix('clips',{'broadcaster_id':uid,'first':25})['data']
    items=[{'id':c['id'],'title':c['title'],'url':c['url'],'thumbnail':c.get('thumbnail_url','')} for c in clips]
    try:
        for i in range(0,len(items),10):
            group=items[i:i+10]
            urls=helix('clips/downloads',{'editor_id':uid,'broadcaster_id':uid,'clip_id':[c['id'] for c in group]})['data']
            mapped={x['clip_id']:x.get('landscape_download_url') for x in urls}
            for c in group:
                if mapped.get(c['id']):c['playback']=mapped[c['id']]
    except Exception:pass
    with lock: favs=[x.strip().lower() for x in state['channels'] if x.strip()][:30]
    recommendations=[]
    if favs:
        try:
            for x in helix('streams',{'user_login':favs,'first':30})['data']:
                recommendations.append({'name':x['user_name'],'login':x['user_login'],'title':x['title'],'game':x['game_name'],'thumbnail':x['thumbnail_url'].replace('{width}','320').replace('{height}','180'),'viewers':x['viewer_count']})
        except Exception:pass
    with lock:state['twitch']={'connected':True,'channel':channel,'id':uid,'live':bool(live),'viewers':live.get('viewer_count',0),'title':live.get('title',''),'game':live.get('game_name',''),'clips':items,'recommended':recommendations,'eventsub':state.get('twitch',{}).get('eventsub',[])}
    return uid
def twitch_loop():
    last_follows=None
    while True:
        try:
            with config_lock:configured=bool(config['clientId'] and config['token'])
            if configured:
                uid=twitch_refresh()
                try:
                    followers=helix('channels/followers',{'broadcaster_id':uid,'first':10})
                    ids={x['user_id'] for x in followers['data']}
                    with lock:
                        state['twitch']['followers']=followers.get('total')
                        if last_follows is not None and 'channel.follow' not in state['twitch'].get('eventsub',[]):
                            for f in reversed(followers['data']):
                                if f['user_id'] not in last_follows:event('Nouveau follow · '+f['user_name'],'follow')
                        last_follows=ids
                except Exception: pass
            else:
                last_follows=None
                with lock:state['twitch']={}
        except Exception:
            with lock:state['twitch']={'connected':False,'error':'Vérifie les identifiants Twitch et les autorisations.'}
        time.sleep(30)
def eventsub_loop():
    recent=[]
    while True:
        ws=None
        try:
            with config_lock: credentials=(config['clientId'],config['token'],config['channel'])
            if not all(credentials):time.sleep(5);continue
            uid=helix('users',{'login':credentials[2]})['data'][0]['id']
            ws=WS('eventsub.wss.twitch.tv',443,'/ws',True)
            welcome=ws.recv()
            sid=welcome['payload']['session']['id']
            ws.sk.settimeout(35)
            specs=[('channel.follow','2',{'broadcaster_user_id':uid,'moderator_user_id':uid}),('channel.subscribe','1',{'broadcaster_user_id':uid}),('channel.subscription.message','1',{'broadcaster_user_id':uid}),('channel.subscription.gift','1',{'broadcaster_user_id':uid}),('channel.cheer','1',{'broadcaster_user_id':uid}),('channel.raid','1',{'to_broadcaster_user_id':uid}),('channel.channel_points_custom_reward_redemption.add','1',{'broadcaster_user_id':uid}),('channel.chat.message','1',{'broadcaster_user_id':uid,'user_id':uid})]
            active=[]
            for kind,version,condition in specs:
                try:
                    helix('eventsub/subscriptions',body={'type':kind,'version':version,'condition':condition,'transport':{'method':'websocket','session_id':sid}})
                    active.append(kind)
                except Exception:pass
            with lock:state.setdefault('twitch',{})['eventsub']=active
            if not active:raise OSError('Aucun événement autorisé')
            while True:
                with config_lock:
                    if credentials!=(config['clientId'],config['token'],config['channel']):break
                msg=ws.recv();meta=msg.get('metadata',{});typ=meta.get('message_type')
                if typ=='session_reconnect':
                    target=urlsplit(msg['payload']['session']['reconnect_url'])
                    if target.scheme!='wss' or target.hostname!='eventsub.wss.twitch.tv':raise OSError('URL EventSub inattendue')
                    new=WS(target.hostname,443,target.path+('?' +target.query if target.query else ''),True)
                    new.recv();new.sk.settimeout(35);ws.close();ws=new;continue
                if typ=='revocation':
                    with lock:
                        state.setdefault('twitch',{})['eventsub']=[x for x in active if x!=meta.get('subscription_type')]
                    continue
                if typ!='notification':continue
                mid=meta.get('message_id')
                if mid in recent:continue
                recent=(recent+[mid])[-200:]
                e=msg['payload']['event'];kind=meta.get('subscription_type','')
                if kind=='channel.chat.message':
                    with lock:
                        state['messages']=(state.get('messages',[])+[{'name':str(e.get('chatter_user_name',''))[:100],'text':str(e.get('message',{}).get('text',''))[:300]}])[-20:]
                    continue
                name=e.get('user_name') or e.get('from_broadcaster_user_name') or 'Quelqu’un'
                label={'channel.follow':'Nouveau follow','channel.subscribe':'Nouvel abonnement','channel.subscription.message':'Réabonnement','channel.subscription.gift':'Abonnements offerts','channel.cheer':'Bits','channel.raid':'Raid','channel.channel_points_custom_reward_redemption.add':'Récompense : '+str(e.get('reward',{}).get('title',''))}.get(kind,kind)
                short={'channel.follow':'follow','channel.subscribe':'sub','channel.subscription.message':'sub','channel.subscription.gift':'sub','channel.raid':'raid','channel.cheer':'bits'}.get(kind,'reward')
                with lock:event(label+' · '+name,short)
        except Exception:pass
        finally:
            if ws:
                try:ws.close()
                except OSError:pass
            with lock:state.setdefault('twitch',{})['eventsub']=[]
        time.sleep(10)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,format,*args):
        if self.path not in ('/api/state','/api/info'):super().log_message(format,*args)
    def send_data(self,data,kind='application/json',code=200):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def do_GET(self):
        path=self.path.split('?')[0]
        if path=='/api/info':
            self.send_data({'address':'http://'+lan_address()+':8765','version':'2.6'})
        elif path=='/api/state':
            with lock: self.send_data(state)
        elif path in ('/','/index.html'):
            self.send_data((ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        else: self.send_data({'error':'Not found'},code=404)
    def do_POST(self):
        if self.path not in ('/api/state','/api/obs','/api/config'): return self.send_data({},code=404)
        auth=authorize(self.client_address[0],self.headers.get('X-Iron-Key',''))
        if auth!=200: return self.send_data({'error':'Too many attempts' if auth==429 else 'Unauthorized'},code=auth)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768: raise ValueError()
            p=json.loads(self.rfile.read(n))
            if not isinstance(p,dict): raise ValueError()
            if self.path=='/api/obs':
                try:return self.send_data(obs_action(p))
                except Exception as exc:
                    with lock:state.setdefault('obs',{})['connected']=False
                    return self.send_data({'error':str(exc)[:200]},code=502)
            if self.path=='/api/config':
                if self.client_address[0] not in ('127.0.0.1','::1'):return self.send_data({'error':'Configure les identifiants depuis le PC principal (localhost).'},code=400)
                allowed={'obsPort','obsPassword','clientId','token','channel'}
                if any(k not in allowed for k in p):raise ValueError()
                if 'obsPort' in p and (type(p['obsPort'])!=int or not 1<=p['obsPort']<=65535):raise ValueError()
                if any(not isinstance(v,str) or len(v)>1000 for k,v in p.items() if k!='obsPort'):raise ValueError()
                with config_lock:
                    config.update(p)
                    CONFIGFILE.write_text(json.dumps(config),encoding='utf-8')
                return self.send_data({'ok':True})
            for k,v in p.items():
                if k=='scene' and v in SCENES: continue
                if k=='tv' and v in TV_MODES: continue
                if k in ('name','tagline','mic','camera') and isinstance(v,str) and len(v)<=200: continue
                if k=='accent' and isinstance(v,str) and len(v)==7 and v[0]=='#' and all(c in '0123456789abcdefABCDEF' for c in v[1:]): continue
                if k in ('alerts','tvfx','clock','autoClips') and type(v)==bool: continue
                if k=='countdown' and type(v)==int and 0<=v<=9999999999999: continue
                if k=='sceneMap' and isinstance(v,dict) and all(a in SCENES and isinstance(b,str) and len(b)<=200 for a,b in v.items()):continue
                if k=='game' and isinstance(v,str) and len(v)<=200: continue
                if k in ('clips','channels') and isinstance(v,list) and len(v)<=100 and all(isinstance(x,str) and len(x)<=1000 for x in v): continue
                if k in ('clip','tvclip') and type(v)==int and 0<=v<1000000: continue
                if k=='event' and isinstance(v,dict) and isinstance(v.get('text'),str) and len(v['text'])<=300: p[k]={'text':v['text'],'kind':str(v.get('kind','info'))[:30],'time':int(time.time()*1000)};continue
                raise ValueError()
            with lock:
                state.update(p)
                if 'event' in p:state['history']=(state.get('history',[])+[p['event']])[-40:]
                persist()
                self.send_data(state)
        except (ValueError,TypeError,KeyError): self.send_data({'error':'Invalid request'},code=400)
if __name__=='__main__':
    print('IronControl — http://localhost:8765')
    print('Code PIN de la régie (4 chiffres) : '+KEY)
    try:
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('192.0.2.1',80));print('TV / mobile : http://'+s.getsockname()[0]+':8765');s.close()
    except OSError: pass
    print('Réseau privé uniquement. Ne pas ouvrir le port sur Internet.')
    threading.Thread(target=twitch_loop,daemon=True).start()
    threading.Thread(target=eventsub_loop,daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',8765),Handler).serve_forever()
