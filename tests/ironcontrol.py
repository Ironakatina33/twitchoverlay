"""Regression checks with a temporary studio profile."""
from pathlib import Path
import runpy
import tempfile
import shutil

source = Path(__file__).resolve().parents[1] / 'v2/server.py'
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'server.py'
    shutil.copyfile(source, path)
    api = runpy.run_path(str(path))
    state = api['state']
    links = api['scene_links']
    names = ['02 · BRB', 'Jeu + Chat', 'Gameplay PC', 'Fin du live']
    assert links(names, {}, True) == dict(pause=names[0], gamechat=names[1], game=names[2], end=names[3])
    assert links(['Pause A', 'Pause B'], {}, True) == {}
    assert links(names, {'intro': names[0]}, True)['intro'] == names[0]
    assert links(names, {}, False) == {}
    for value in (8, 24):
        api['sample_stream']({'id':'alpha','started_at':'2026-01-01T12:00:00Z','viewer_count':value}, 'studio')
    assert state['session']['sum'] == 32 and state['session']['peak'] == 24
    state['twitch']['live'] = True
    api['audience_action'](dict(action='open', question='Défi ?', a='Solo', b='Duo'))
    for i, choice in enumerate(['1','2','2']):
        api['chat_message']({'chatter_user_id':'alice','message':{'text':choice}}, str(i))
    assert state['vote']['counts'] == [0,1] and state['session']['messages'] == 3
    api['audience_action']({'action':'close'})
    api['chat_message']({'chatter_user_id':'bob','message':{'text':'1'}}, '4')
    assert state['vote']['counts'] == [0,1]
    api['audience_action']({'action':'clear'})
    assert state['vote'] is None
    api['audience_action']({'action':'spotlight','id':'4'})
    assert state['spotlight']['text']=='1'
    api['audience_action']({'action':'unpin'})
    assert state['spotlight'] is None
    api['audience_action']({'action':'marker','label':'Boss final'})
    assert state['markers'][-1]['offset'] is not None
    state['twitch']['live']=False
    api['audience_action']({'action':'marker'})
    assert state['markers'][-1]['offset'] is None
    restored=runpy.run_path(str(path))
    assert restored['state']['markers']==state['markers']

    # Exercise the same chat and operator paths used by EventSub and the remote.
    start=api['start_round']
    controls=api['game_action']
    chat=api['chat_message']
    state['twitch']['eventsub']=['channel.chat.message']
    start('number',False)
    game=state['arcade']
    answer=chat.__globals__['round_answer']
    if answer>1:
        chat({'chatter_user_name':'A','chatter_user_id':'a','message':{'text':'!nombre 1'}},'n1')
        assert game['low']==2
    chat({'chatter_user_name':'B','chatter_user_id':'b','message':{'text':'!nombre '+str(answer)}},'n2')
    assert not game['open'] and game['top']==[{'name':'B','points':10}]
    start('word',True)
    game=state['arcade']
    word=chat.__globals__['round_answer']
    assert game['letters'].replace(' ','').lower()!=word
    chat({'chatter_user_name':'B','chatter_user_id':'b','message':{'text':'!mot '+word}},'w1')
    assert game['open'] and not game['players']
    controls({'action':'try','text':'!mot '+word.upper(),'id':game['id']})
    assert not game['open'] and game['players']==1
    start('boss',False)
    game=state['arcade']
    attack={'chatter_user_name':'A','chatter_user_id':'a','message':{'text':'!attaque'}}
    chat(attack,'b1')
    hp=game['hp']
    chat(attack,'b2')
    assert hp==game['hp'] and hp<100
    for i in range(20):
        chat(dict(attack,chatter_user_id=str(i)),'boss'+str(i))
    assert game['hp']==0 and not game['open']
    start('word',False)
    game=state['arcade']
    game['ends']=0
    api['expire_round']()
    assert not game['open'] and 'Temps écoulé' in game['result']
    controls({'action':'clear','id':game['id']})
    assert state['arcade'] is None
    start('number',False)
    state['twitch']['id']='123'
    game=state['arcade']
    calls=[]
    def mock_helix(path,body):
        calls.append((path,body))
        return {'data':[{'is_sent':True}]}
    api['announce_game'].__globals__['helix']=mock_helix
    api['announce_game'](game['id'])
    assert game['announcement']=='sent' and calls[0][1]['sender_id']=='123'
    try:api['announce_game'](game['id'])
    except ValueError:pass
    assert len(calls)==1

    # OBS rejects Identify with a close frame (4009). Only a deliberate retry
    # or a settings save may submit another Identify with the same credentials.
    import struct
    from unittest.mock import patch
    class ObsPeer:
        attempts=0
        def __init__(self,host,port):
            self.hello=True
        def recv(self):
            if self.hello:
                self.hello=False
                return {'op':0,'d':{'authentication':{'salt':'salt','challenge':'challenge'}}}
            raise api['WebSocketClosed'](struct.pack('!H',4009))
        def send(self,data):
            ObsPeer.attempts+=1
        def close(self):pass
    api['config']['obsPassword']=''
    with patch.dict(api['obs_connect'].__globals__,WS=ObsPeer):
        for password,expected in [('',0),('incorrect',1)]:
            with api['obs_settings']:
                api['config']['obsPassword']=password
                api['retry_obs']()
            for _ in range(3):
                try:api['obs_connect']()
                except api['ObsAuthError']:pass
                else:raise AssertionError('Expected an authentication refusal')
            assert ObsPeer.attempts==expected
        try:api['obs_action']({'action':'inspect','retry':True})
        except api['ObsAuthError']:pass
        assert ObsPeer.attempts==2
