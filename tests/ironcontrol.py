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
