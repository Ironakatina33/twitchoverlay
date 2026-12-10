from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from datetime import datetime
import re, unicodedata
import json, secrets, threading, hmac, time, socket, hashlib, base64, struct, ssl
from urllib.request import Request, urlopen
from urllib.error import HTTPError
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
config={'obsPort':4455,'obsPassword':'','clientId':'','token':'','channel':'ironakatina','refreshToken':'','expiresAt':0}
try: config.update(json.loads(CONFIGFILE.read_text(encoding='utf-8')))
except (OSError,ValueError): pass
config_lock=threading.Lock()
oauth_lock=threading.Lock()
device={}
SCOPES='moderator:read:followers channel:read:subscriptions bits:read channel:read:redemptions channel:manage:clips user:read:chat'
def save_config():
    tmp=CONFIGFILE.with_suffix('.tmp');tmp.write_text(json.dumps(config),encoding='utf-8');tmp.replace(CONFIGFILE)
def oauth_request(path,params):
    req=Request('https://id.twitch.tv/oauth2/'+path,data=urlencode(params).encode(),headers={'Content-Type':'application/x-www-form-urlencoded'})
    try:
        with urlopen(req,timeout=12) as res:return json.load(res)
    except HTTPError as exc:
        try:return json.load(exc)
        except Exception:return {'message':'Autorisation Twitch refusée'}
def twitch_device(p):
    global device
    with oauth_lock:
        if p.get('action')=='start':
            cid=str(p.get('clientId','')).strip()
            if not cid or len(cid)>200:raise ValueError('Client ID requis')
            scopes=SCOPES+(' user:write:chat' if p.get('writeChat') is True else '')
            result=oauth_request('device',{'client_id':cid,'scopes':scopes})
            if 'device_code' not in result:raise ValueError(str(result.get('message','Impossible de démarrer Twitch'))[:200])
            device={'scopes':scopes,'clientId':cid,'channel':str(p.get('channel','ironakatina'))[:100],'code':result['device_code'],'until':time.monotonic()+int(result['expires_in']),'interval':max(5,int(result.get('interval',5))),'last':0}
            return {'user_code':result['user_code'],'verification_uri':result['verification_uri'],'interval':device['interval']}
        if p.get('action')!='check' or not device:raise ValueError('Lance une connexion Twitch')
        if time.monotonic()>device['until']:device={};return {'status':'expired'}
        if time.monotonic()-device['last']<device['interval']:return {'status':'pending'}
        device['last']=time.monotonic()
        result=oauth_request('token',{'client_id':device['clientId'],'scopes':device['scopes'],'device_code':device['code'],'grant_type':'urn:ietf:params:oauth:grant-type:device_code'})
        if 'access_token' not in result:
            msg=str(result.get('message',''))
            if 'pending' in msg or 'slow_down' in msg:
                if 'slow_down' in msg:device['interval']+=5
                return {'status':'pending','interval':device['interval']}
            device={};return {'status':'error','message':msg[:200]}
        with config_lock:
            config.update({'clientId':device['clientId'],'channel':device['channel'],'token':result['access_token'],'refreshToken':result.get('refresh_token',''),'expiresAt':int(time.time())+int(result.get('expires_in',3600))});save_config()
        device={};return {'status':'connected'}
def refresh_token_if_needed():
    with oauth_lock:
        with config_lock:cid=config['clientId'];refresh=config.get('refreshToken','');expires=config.get('expiresAt',0)
        if not refresh or not expires or expires-time.time()>120:return
        result=oauth_request('token',{'client_id':cid,'grant_type':'refresh_token','refresh_token':refresh})
        if 'access_token' not in result:raise ValueError('Reconnecte Twitch')
        with config_lock:
            if config.get('refreshToken')!=refresh:return
            config.update({'token':result['access_token'],'refreshToken':result.get('refresh_token',refresh),'expiresAt':int(time.time())+int(result.get('expires_in',3600))});save_config()
def lan_address():
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sk:
            sk.connect(('192.0.2.1',80));return sk.getsockname()[0]
    except OSError: return 'localhost'
def persist():
    tmp=STATEFILE.with_suffix('.tmp')
    tmp.write_text(json.dumps({k:v for k,v in state.items() if k not in ('obs','twitch','event','messages','vote','spotlight','arcade')},ensure_ascii=False),encoding='utf-8')
    tmp.replace(STATEFILE)
def event(text,kind='info'):
    item={'text':text[:300],'kind':kind,'time':int(time.time()*1000)}
    state['event']=item
    state['history']=(state.get('history',[])+[item])[-40:]

try: state.update(json.loads(STATEFILE.read_text(encoding='utf-8')))
except (OSError,ValueError): pass
state['obs']={};state['twitch']={};state['event']=None
lock=threading.Lock()
state.update(messages=[],vote=None,spotlight=None,arcade=None)
state.setdefault("markers",[])
state.setdefault('tvChat',True)
state.setdefault('autoScenes',True)
voters={}
last_applause=0
ALIASES={
    'intro':('intro','starting soon','starting','demarrage','debut','attente','countdown'),
    'chat':('just chatting','chatting','discussion','bavardage','talk','chat'),
    'game':('gameplay','gaming','game','jeu','capture jeu'),
    'gamechat':('game chat','jeu discussion','jeu chat','gameplay chat'),
    'react':('react','reaction'), 'pause':('pause','brb','be right back','entracte'),
    'clips':('clips','highlights','replay'), 'end':('fin','ending','outro','aftershow'),
    'black':('noir','black','blackout')
}
def words(name):
    plain=unicodedata.normalize('NFKD',name.casefold())
    return re.findall(r'[a-z0-9]+',''.join(c for c in plain if not unicodedata.combining(c)))

def scene_links(names,manual,automatic):
    links={k:v for k,v in manual.items() if v in names}
    if not automatic: return links
    choices={}
    for name in names:
        if name in links.values(): continue
        tokens=set(words(name))
        matches=[]
        for key,aliases in ALIASES.items():
            score=max((len(alias.split()) for alias in aliases if set(alias.split())<=tokens),default=0)
            if score: matches.append((score,key))
        matches.sort(reverse=True)
        if matches and (len(matches)==1 or matches[0][0]>matches[1][0]):
            score,key=matches[0]
            choices.setdefault(key,[]).append((score,name))
    for key,candidates in choices.items():
        candidates.sort(reverse=True)
        if key not in links and (len(candidates)==1 or candidates[0][0]>candidates[1][0]):
            links[key]=candidates[0][1]
    return links

def sample_stream(live,channel):
    if not live: return
    session=state.get('session',{})
    if session.get('id')!=live['id']:
        session={'id':live['id'],'channel':channel,'start':live['started_at'],'samples':0,'sum':0,'peak':0,'messages':0,'trend':[]}
        state['session']=session
    viewers=live.get('viewer_count',0)
    session['samples']+=1
    session['sum']+=viewers
    session['peak']=max(session['peak'],viewers)
    session['trend']=(session['trend']+[viewers])[-60:]
    persist()

# Round secrets and per-player cooldowns stay on the PC.
round_answer=None
round_players={}
round_last_play={}
ARCADE_WORDS=('manette','donjon','potion','bouclier','portail','dragon','console','arcade','inventaire','victoire','diamant','cristal','armure','taverne','planete','niveau','coffre','etoile','avatar','pixel')
GAME_TITLES={'number':'Nombre mystère','word':'Lettres mêlées','boss':'Boss du chat'}

def finish_round(result):
    game=state['arcade']
    game.update(open=False,result=result,finished=int(time.time()*1000))

def expire_round():
    game=state['arcade']
    if game and game['open'] and time.time()*1000>=game['ends']:
        answer=' La réponse était '+str(round_answer)+'.' if game['kind']!='boss' else ' Le boss conserve '+str(game['hp'])+' PV.'
        finish_round('Temps écoulé.'+answer)

def start_round(kind,practice):
    global round_answer
    if kind not in GAME_TITLES:raise ValueError('Jeu inconnu.')
    expire_round()
    if state['arcade'] and state['arcade']['open']:raise ValueError('Termine la manche en cours.')
    if not practice and 'channel.chat.message' not in state['twitch'].get('eventsub',[]):
        raise ValueError('Connecte le chat Twitch ou lance un essai local.')
    round_players.clear()
    round_last_play.clear()
    game={'id':secrets.token_hex(8),'kind':kind,'title':GAME_TITLES[kind],'practice':practice,'open':True,
          'ends':int(time.time()*1000)+90000,'players':0,'top':[],'last':'','result':'','announcement':''}
    if kind=='number':
        round_answer=1+secrets.randbelow(100)
        game.update(low=1,high=100,rule='Devine le nombre avec !nombre 42.')
    elif kind=='word':
        round_answer=secrets.choice(ARCADE_WORDS)
        letters=list(round_answer)
        while ''.join(letters)==round_answer:secrets.SystemRandom().shuffle(letters)
        game.update(letters=' '.join(letters).upper(),rule='Remets les lettres dans l’ordre avec !mot suivi de ta réponse.')
    else:
        round_answer=None
        game.update(hp=100,rule='Tape !attaque pour frapper le boss. Une attaque toutes les 4 secondes par joueur.')
    state['arcade']=game

def play_round(text,user,name,practice=False):
    expire_round()
    g=state['arcade']
    if not g or not g['open'] or practice!=g['practice'] or not user:return False
    parts=text.strip().casefold().split()
    if not parts:return
    now=time.monotonic()
    if now-round_last_play.get(user,-100)<(4 if g['kind']=='boss' else 1):return
    points=0
    if g['kind']=='number':
        if len(parts)!=2 or parts[0]!='!nombre' or not re.fullmatch('[0-9]{1,3}',parts[1]):return
        n=int(parts[1])
        if not g['low']<=n<=g['high']:return
        if n==round_answer:
            points=10
            finish_round(name+' a trouvé le nombre '+str(n)+' !')
        elif n<round_answer:g['low']=n+1
        else:g['high']=n-1
        g['last']=name+' propose '+str(n)
    elif g['kind']=='word':
        if len(parts)!=2 or parts[0]!='!mot' or not parts[1].isalpha():return
        if ''.join(words(parts[1]))==round_answer:
            points=10
            finish_round(name+' a trouvé « '+round_answer+' » !')
        g['last']=name+' a proposé un mot'
    else:
        if parts!=['!attaque']:return
        points=min(g['hp'],8+secrets.randbelow(8))
        g['hp']-=points
        g['last']=name+' inflige '+str(points)+' dégâts'
        if not g['hp']:finish_round('Victoire du chat ! '+name+' porte le dernier coup.')
    round_last_play[user]=now
    entry=round_players.setdefault(user,{'name':name,'points':0})
    entry['points']+=points
    g['players']=len(round_players)
    g['top']=sorted((p.copy() for p in round_players.values() if p['points']),key=lambda p:-p['points'])[:3]
    return True

def game_action(p):
    expire_round()
    if p.get('action')=='start':
        start_round(p.get('kind'),p.get('practice') is True)
        return
    g=state['arcade']
    if not g or p.get('id')!=g['id']:raise ValueError('Cette manche est terminée.')
    if p.get('action')=='try' and g['open'] and g['practice']:
        if not play_round(str(p.get('text',''))[:100],'local','Régie',True):
            raise ValueError('Vérifie la commande, la fourchette ou le délai entre deux essais.')
    elif p.get('action')=='end' and g['open']:
        finish_round('Manche arrêtée par la régie.'+(' Réponse : '+str(round_answer) if round_answer else ''))
    elif p.get('action')=='clear' and not g['open']:state['arcade']=None
    else:raise ValueError('Commande indisponible.')

def announce_game(round_id):
    with lock:
        expire_round()
        g=state['arcade']
        if not g or g['id']!=round_id or not g['open'] or g['practice']:raise ValueError('Sélectionne une manche Twitch en cours.')
        uid=state['twitch'].get('id')
        if not uid:raise ValueError('Connecte la chaîne Twitch.')
        if g['announcement'] in ('pending','sent'):raise ValueError('Annonce déjà demandée.')
        g['announcement']='pending'
        prompt={'number':'De 1 à 100.','word':g.get('letters',''),'boss':'100 PV.'}[g['kind']]
        message=g['title']+' · '+prompt+' '+g['rule']
    try:
        data=helix('chat/messages',body={'broadcaster_id':uid,'sender_id':uid,'message':message})
        if not any(row.get('is_sent') for row in data.get('data',[])):raise ValueError('Twitch a refusé le message.')
    except Exception as exc:
        with lock:g['announcement']='error'
        raise ValueError('Annonce refusée ou non confirmée. Vérifie le chat et l’autorisation d’écriture dans Connexions.') from exc
    with lock:g['announcement']='sent'


def chat_message(e,mid):
    global last_applause
    text=str(e.get('message',{}).get('text',''))[:300]
    message={'id':mid,'name':str(e.get('chatter_user_name',''))[:100],'text':text,'time':int(time.time()*1000)}
    state['messages']=(state['messages']+[message])[-30:]
    if state.get('session') and state['twitch'].get('live'):
        state['session']['messages']+=1
    if text.strip().casefold()=='!gg' and time.monotonic()-last_applause>=10:
        last_applause=time.monotonic()
        event('GG de '+message['name']+' !','applause')
    vote=state['vote']
    user=e.get('chatter_user_id')
    play_round(text,user,message['name'])
    if vote and vote['open'] and user and text.strip() in ('1','2'):
        choice=int(text.strip())-1
        if user in voters:vote['counts'][voters[user]]-=1
        vote['counts'][choice]+=1
        voters[user]=choice

def audience_action(p):
    op=p.get('action')
    if op=='marker':
        label=p.get('label','')
        if not isinstance(label,str) or len(label)>120:raise ValueError()
        now=time.time()
        session=state.get('session') or {}
        offset=None
        if session.get('start') and state['twitch'].get('live'):
            start=datetime.fromisoformat(session['start'].replace('Z','+00:00')).timestamp()
            offset=max(0,int(now-start))
        state['markers']=(state['markers']+[{'label':label.strip() or 'Moment à revoir','scene':state['scene'],
                          'time':int(now*1000),'offset':offset}])[-250:]
        persist()
    elif op=='spotlight':
        msg=next((m for m in reversed(state['messages']) if m.get('id')==p.get('id')),None)
        if not msg: raise ValueError('Message expiré')
        state['spotlight']={'name':msg['name'],'text':msg['text'],'until':int(time.time()*1000)+30000}
    elif op=='unpin':
        state['spotlight']=None
    elif op=='open':
        if state['vote'] and state['vote']['open']:raise ValueError()
        fields=[p.get(k) for k in ('question','a','b')]
        if any(not isinstance(v,str) or not v.strip() or len(v)>100 for v in fields):raise ValueError()
        voters.clear()
        state['vote']={'question':fields[0].strip(),'options':[v.strip() for v in fields[1:]],'counts':[0,0],'open':True}
    elif op=='close' and state['vote']:state['vote']['open']=False
    elif op=='clear':
        state['vote']=None
        voters.clear()
    elif op=='testChat':
        msg={'id':secrets.token_hex(8),'name':'Test régie','text':'Salut le stream 👋','time':int(time.time()*1000)}
        state['messages']=(state['messages']+[msg])[-30:]
    else: raise ValueError()
    return {'ok':True}

# Minimal RFC6455 client, restricted to configured OBS loopback and Twitch official host.
class WebSocketClosed(OSError):
    def __init__(self,payload):
        self.code=int.from_bytes(payload[:2],'big') if len(payload)>=2 else None
        super().__init__('Connexion fermée')

class ObsAuthError(OSError):
    pass

obs_settings=threading.Condition(config_lock)
obs_login_lock=threading.Lock()
obs_revision=0
obs_rejection=None

def retry_obs():
    global obs_revision,obs_rejection
    # Caller holds config_lock.
    obs_revision+=1
    obs_rejection=None
    obs_settings.notify_all()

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
            if op==8:raise WebSocketClosed(data)
            if op==9:self.send(data,10);continue
            if op==10:continue
            parts.append(data)
            if a&128:return json.loads(b''.join(parts))
def obs_connect():
    global obs_rejection
    with obs_login_lock:
        with config_lock:
            if obs_rejection:
                raise ObsAuthError(obs_rejection)
            port,password,revision=config['obsPort'],config['obsPassword'],obs_revision
        try:
            return obs_identify(port,password)
        except ObsAuthError as exc:
            with config_lock:
                if revision==obs_revision:obs_rejection=str(exc)
            raise

def obs_identify(port,password):
    ws=WS('127.0.0.1',port)
    try:
        hello=ws.recv()
        if hello.get('op')!=0:raise OSError('OBS Hello absent')
        ident={'rpcVersion':1,'eventSubscriptions':0}
        auth=hello['d'].get('authentication')
        if auth:
            if not password:raise ObsAuthError('OBS demande un mot de passe. Copie-le depuis OBS dans Connexions, puis enregistre.')
            secret=base64.b64encode(hashlib.sha256((password+auth['salt']).encode()).digest()).decode()
            ident['authentication']=base64.b64encode(hashlib.sha256((secret+auth['challenge']).encode()).digest()).decode()
        ws.send({'op':1,'d':ident})
        try:
            identified=ws.recv()
        except WebSocketClosed as exc:
            if exc.code==4009:
                raise ObsAuthError('OBS a refusé le mot de passe. Vérifie le port et le mot de passe dans Connexions, puis enregistre.') from exc
            raise
        if identified.get('op')!=2:raise OSError('Réponse OBS inattendue')
        return ws
    except Exception:
        ws.close()
        raise

def obs_call(ws,kind,data=None):
    rid=secrets.token_hex(8)
    ws.send({'op':6,'d':{'requestType':kind,'requestId':rid,'requestData':data or {}}})
    for _ in range(20):
        msg=ws.recv()
        if msg.get('op')==7 and msg['d'].get('requestId')==rid:
            d=msg['d']
            if not d['requestStatus']['result']:raise OSError(d['requestStatus'].get('comment','Commande OBS refusée'))
            return d.get('responseData',{})
    raise OSError('Pas de réponse OBS')

def obs_request(kind,data=None):
    ws=obs_connect()
    try:
        return obs_call(ws,kind,data)
    finally: ws.close()
def obs_snapshot(ws):
    scenes=obs_call(ws,'GetSceneList')
    current=scenes['currentProgramSceneName']
    preview=scenes.get('currentPreviewSceneName') or ''
    items={}
    for scene in dict.fromkeys(filter(None,(current,preview))):
        rows=obs_call(ws,'GetSceneItemList',{'sceneName':scene})['sceneItems']
        items[scene]=[{'id':row['sceneItemId'],'name':row['sourceName'],'visible':row['sceneItemEnabled']} for row in reversed(rows)]
    inputs=obs_call(ws,'GetInputList')['inputs']
    return {'connected':True,'current':current,'preview':preview,'items':items,
            'scenes':[row['sceneName'] for row in scenes['scenes']],
            'inputs':[row['inputName'] for row in inputs]}

def obs_monitor():
    while True:
        ws=None
        try:
            with config_lock: connection=(config['obsPort'],config['obsPassword'])
            ws=obs_connect()
            previous=None
            while True:
                result=obs_snapshot(ws)
                with lock:
                    links=scene_links(result['scenes'],state['sceneMap'],state['autoScenes'])
                    result['links']=links
                    key=(result['current'],tuple(links.items()),state['autoScenes'])
                    if state['autoScenes'] and previous!=key:
                        linked=[k for k,v in links.items() if v==result['current']]
                        if len(linked)==1 and state['scene']!=linked[0]:
                            state['scene']=linked[0]
                            persist()
                    previous=key
                    state['obs']=result
                time.sleep(.65)
                with config_lock:
                    if connection!=(config['obsPort'],config['obsPassword']): break
        except ObsAuthError as exc:
            with lock:state['obs']={'connected':False,'authError':str(exc)}
            with obs_settings:
                obs_settings.wait_for(lambda:obs_rejection is None)
        except (OSError,ValueError,KeyError):
            with lock: state['obs']={'connected':False}
            time.sleep(2)
        finally:
            if ws: ws.close()

def obs_action(p):
    op=p.get('action')
    if op=='inspect':
        if p.get('retry') is True:
            with obs_settings:
                if obs_rejection:retry_obs()
        ws=obs_connect()
        try: return obs_snapshot(ws)
        finally: ws.close()
    if op=='preview':
        return obs_request('SetCurrentPreviewScene',{'sceneName':p['name']})
    if op=='transition':
        # Refuse a stale take when another operator has changed the preview.
        if obs_request('GetCurrentPreviewScene')['currentPreviewSceneName']!=p['name']:
            raise ValueError('La prévisualisation a changé. Vérifie la scène avant la transition.')
        return obs_request('TriggerStudioModeTransition')
    if op=='visibility':
        if type(p.get('id')) is not int or type(p.get('visible')) is not bool or not isinstance(p.get('scene'),str):
            raise ValueError('Source incorrecte')
        return obs_request('SetSceneItemEnabled',{'sceneName':p['scene'],'sceneItemId':p['id'],'sceneItemEnabled':p['visible']})
    if op=='scene':
        return obs_request('SetCurrentProgramScene',{'sceneName':p['name']})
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
    with lock: sample_stream(live,channel)
    return uid
def twitch_loop():
    last_follows=None
    while True:
        try:
            with config_lock:configured=bool(config['clientId'] and config['token'])
            if configured:
                refresh_token_if_needed()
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
                        chat_message(e,mid)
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
            with config_lock: port=config['obsPort']
            self.send_data({'address':'http://'+lan_address()+':8765','version':'3.2.1','obsPort':port})
        elif path=='/api/state':
            with lock:
                expire_round()
                self.send_data(state)
        elif path in ('/','/index.html'):
            self.send_data((ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
        else: self.send_data({'error':'Not found'},code=404)
    def do_POST(self):
        if self.path not in ('/api/state','/api/obs','/api/config','/api/twitch/device','/api/audience','/api/games'): return self.send_data({},code=404)
        auth=authorize(self.client_address[0],self.headers.get('X-Iron-Key',''))
        if auth!=200: return self.send_data({'error':'Too many attempts' if auth==429 else 'Unauthorized'},code=auth)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768: raise ValueError()
            p=json.loads(self.rfile.read(n))
            if not isinstance(p,dict): raise ValueError()
            if self.path=='/api/games':
                try:
                    if p.get('action')=='announce':announce_game(p.get('id'))
                    else:
                        with lock:game_action(p)
                    return self.send_data({'ok':True})
                except ValueError as exc:return self.send_data({'error':str(exc)},code=400)
            if self.path=='/api/audience':
                with lock: result=audience_action(p)
                return self.send_data(result)
            if self.path=='/api/obs':
                try:
                    result=obs_action(p)
                    if p.get('snapshot') is True:
                        result=obs_action({'action':'inspect'})
                        with lock: state['obs']=result
                    return self.send_data(result)
                except Exception as exc:
                    return self.send_data({'error':str(exc)[:200]},code=502)
            if self.path=='/api/twitch/device':
                if self.client_address[0] not in ('127.0.0.1','::1'):return self.send_data({'error':'Connecte Twitch depuis le PC principal.'},code=400)
                try:return self.send_data(twitch_device(p))
                except Exception as exc:return self.send_data({'error':str(exc)[:200]},code=400)
            if self.path=='/api/config':
                if self.client_address[0] not in ('127.0.0.1','::1'):return self.send_data({'error':'Configure les identifiants depuis le PC principal (localhost).'},code=400)
                allowed={'obsPort','obsPassword','clientId','token','channel'}
                if any(k not in allowed for k in p):raise ValueError()
                if 'obsPort' in p and (type(p['obsPort'])!=int or not 1<=p['obsPort']<=65535):raise ValueError()
                if any(not isinstance(v,str) or len(v)>1000 for k,v in p.items() if k!='obsPort'):raise ValueError()
                with config_lock:
                    config.update(p)
                    if 'token' in p or 'clientId' in p:config.update({'refreshToken':'','expiresAt':0})
                    save_config()
                    if 'obsPort' in p or 'obsPassword' in p:retry_obs()
                return self.send_data({'ok':True})
            for k,v in p.items():
                if k=='scene' and v in SCENES: continue
                if k=='tv' and v in TV_MODES: continue
                if k in ('name','tagline','mic','camera') and isinstance(v,str) and len(v)<=200: continue
                if k=='accent' and isinstance(v,str) and len(v)==7 and v[0]=='#' and all(c in '0123456789abcdefABCDEF' for c in v[1:]): continue
                if k in ('alerts','tvfx','clock','autoClips','tvChat','autoScenes') and type(v)==bool: continue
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
    threading.Thread(target=obs_monitor,daemon=True).start()
    threading.Thread(target=twitch_loop,daemon=True).start()
    threading.Thread(target=eventsub_loop,daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',8765),Handler).serve_forever()
