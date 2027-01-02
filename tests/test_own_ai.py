"""Offline. Only invented shops, temporary configuration and in-process HTTP doubles."""
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import start
from desk import settings,speech
from desk.ai_reply import decode
from desk.configure_ai import configure
from desk.engine import Desk
from desk.own_ai import target
from support import config, Fake

LOCAL='http://127.0.0.1:11434/v1/chat/completions'
RESP='https://my-service.example.invalid/v1/responses'
MSG='https://my-service.example.invalid/v1/messages'
DEMO='fictional-test-value'
TEXT='我想请教一件事情'


class Reply:
    def __init__(self, result, status=200):
        self.calls=[]
        self.status=status
        self.result=result
        self.closed=0
    def __call__(self,host,port,timeout):
        self.calls.append([host,port,timeout])
        return self
    def request(self,method,path,body,headers):
        self.calls[-1].extend((method,path,json.loads(body),headers))
    def getresponse(self):
        if isinstance(self.result,Exception):
            raise self.result
        return self
    def read(self,n):
        data=self.result if type(self.result) is bytes else json.dumps(self.result).encode()
        return data[:n]
    def close(self):
        self.closed+=1


def profile(url,name='desk-demo',key=DEMO):
    c=config()
    c['model'].update(url=url,name=name,key=key,share_text=True)
    return settings.validate(c)


class PersonalAI(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file=self.home/'config.json'
        self.enterContext(patch.dict(os.environ,{'OPENAI_API_KEY':'not-for-the-desk','MODEL_API_KEY':'not-for-the-desk'}))

    def save(self,c):
        self.file.write_text(json.dumps(c))
        self.file.chmod(0o600)

    def wizard(self,answers,secret=DEMO):
        lines=[]
        q=iter(answers)
        result=configure(self.home,ask=lambda _:next(q),secret=lambda:secret,tell=lines.append)
        self.assertNotIn(DEMO,''.join(lines))
        return result

    def test_prepare_before_calls_no_permission(self):
        settings.init(self.home)
        self.assertTrue(self.wizard(['1',LOCAL,'demo','1','2'],''))
        c=settings.parse(self.file.read_bytes())
        self.assertEqual(c['enable'],[])
        self.assertFalse(c['model']['share_text'])
        self.assertFalse(c['billing_acknowledged'])

    def test_update_only_model(self):
        c=config()
        self.save(c)
        self.assertTrue(self.wizard(['1',RESP,'a-model','1','1']))
        actual=settings.get(self.home,True)
        self.assertEqual(actual.pop('model'),dict(url=RESP,name='a-model',key=DEMO,share_text=True))
        c.pop('model')
        self.assertEqual(actual,c)
        if os.name=='posix':
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode),0o600)
        self.assertEqual([x.name for x in self.home.iterdir()],['config.json'])

    def test_only_saved_do_not_connect(self):
        self.save(config())
        self.assertTrue(self.wizard(['1',MSG,'model-A','1','2']))
        c=settings.get(self.home,True)
        reply=Reply({})
        self.assertEqual(speech.ask_model(c,TEXT,reply),'note')
        self.assertFalse(reply.calls)

    def test_remove_and_cancel(self):
        self.save(profile(RESP))
        before=self.file.read_bytes()
        for a in [[''],['2','0'],['1',LOCAL,'other','0'],['1',LOCAL,'other','1','0']]:
            self.assertFalse(self.wizard(a))
            self.assertEqual(self.file.read_bytes(),before)
        self.assertTrue(self.wizard(['2','2']))
        self.assertEqual(settings.get(self.home,True)['model'],dict(key='',name='',url='',share_text=False))

    def test_mid_edit_not_overwritten(self):
        self.save(profile(RESP))
        def change(_):
            step=next(steps)
            if step=='2':
                self.save(profile(MSG))
            return step
        steps=iter(['1',LOCAL,'test','1','2'])
        with self.assertRaises(settings.Problem):
            configure(self.home,ask=change,secret=lambda:'',tell=lambda _:None)
        self.assertEqual(settings.get(self.home,True)['model']['url'],MSG)

    def test_replace_failure_preserves_old(self):
        self.save(profile(MSG))
        old=self.file.read_bytes()
        with patch('desk.configure_ai.os.replace',side_effect=OSError),self.assertRaises(OSError):
            self.wizard(['2','2'])
        self.assertEqual(old,self.file.read_bytes())
        self.assertEqual([self.file],list(self.home.iterdir()))

    def test_no_permission_from_practice(self):
        c=profile(MSG)
        for i,mode in enumerate(['practice','https','loopback','off']):
            if i==2:c=profile(LOCAL)
            if i==3:c['model']['share_text']=False
            d=Desk(self.home,c,live=i!=0,twilio=Fake(),clock=lambda:1800000000)
            self.assertEqual(d.owner('snapshot',{}),d.book.snapshot())
            self.assertNotIn('personal_ai',d.owner('snapshot',{'include_ai':1}))
            v=d.owner('snapshot',{'include_ai':True})
            self.assertEqual(v['personal_ai'],mode)
            for key in [DEMO,c['model']['url'],'desk-demo','not-for-the-desk']:
                self.assertNotIn(key,json.dumps(v))

    def test_terminal_guard_and_offline_check(self):
        self.save(profile(MSG))
        stream=StringIO()
        with patch('sys.stdin.isatty',return_value=False),self.assertRaises(settings.Problem):
            from desk.configure_ai import _private_input
            _private_input()
        with redirect_stdout(stream), patch('desk.configure_ai.configure',return_value=False) as fn:
            self.assertEqual(start.main(['--my-ai','--home',str(self.home)]),0)
            fn.assert_called_once_with(self.home.resolve())
            self.assertEqual(start.main(['--check','--home',str(self.home)]),0)
        self.assertNotIn(DEMO,stream.getvalue())

    def test_no_silent_destination_or_fallback(self):
        for u in [RESP,MSG,LOCAL]:
            c=profile(u)
            for status in (301,307,400,401,403,404,408,429,500,503):
                with self.subTest(status=status,u=u):
                    resp=Reply({},status)
                    self.assertEqual(speech.ask_model(c,TEXT,resp),'note')
                    self.assertEqual(len(resp.calls),1)
                    self.assertEqual(resp.closed,1)
                    self.assertNotIn('not-for-the-desk',str(resp.calls))
            for value in (TimeoutError(),ConnectionError(),b'not-json',b' '*17000,b'{"a":1,"a":2}',{}):
                resp=Reply(value)
                self.assertEqual(speech.ask_model(c,TEXT,resp),'note')
                self.assertEqual(len(resp.calls),1)

    def test_native_responses(self):
        r=Reply(dict(status='completed',output=[dict(type='reasoning'),dict(type='message',
            role='assistant',content=[dict(type='output_text',text='hours')])]))
        self.assertEqual(speech.ask_model(profile(RESP),TEXT,r),'hours')
        host,port,t,verb,path,body,headers=r.calls[0]
        self.assertEqual((host,path,verb),('my-service.example.invalid','/v1/responses','POST'))
        self.assertEqual(headers.get('Authorization'),'Bearer '+DEMO)
        self.assertFalse(body['store'])
        self.assertEqual(body['input'],TEXT)
        self.assertNotIn('tools',body)
        self.assertNotIn('x-api-key',headers)

    def test_native_messages(self):
        r=Reply(dict(role='assistant',type='message',stop_reason='end_turn',content=[dict(type='text',text='location')]))
        self.assertEqual(speech.ask_model(profile(MSG),TEXT,r),'location')
        *_,path,body,headers=r.calls[0]
        self.assertEqual(path,'/v1/messages')
        self.assertEqual(headers.get('x-api-key'),DEMO)
        self.assertIn('anthropic-version',headers)
        self.assertNotIn('Authorization',headers)
        self.assertEqual(body['messages'],[dict(role='user',content=TEXT)])

    def test_local_no_key_or_inheritance(self):
        r=Reply({'choices':[{'message':{'content':'hours'}}]})
        self.assertEqual(speech.ask_model(profile(LOCAL,key=''),TEXT,r),'hours')
        self.assertEqual(r.calls[0][0:2],['127.0.0.1',11434])
        self.assertNotIn('Authorization',r.calls[0][-1])
        self.assertNotIn('not-for-the-desk',str(r.calls))

    def test_openai_chat_new_token_field(self):
        r=Reply({'choices':[{'message':{'content':'location'}}]})
        self.assertEqual(speech.ask_model(profile('https://api.openai.com/v1/chat/completions'),TEXT,r),'location')
        pay=r.calls[0][-2]
        self.assertIn('max_completion_tokens',pay)
        self.assertNotIn('max_tokens',pay)
        self.assertFalse(pay['store'])

    def test_invalid_and_incomplete(self):
        for u in ['https://a.test/v1/messages?key=something','http://external.invalid/v1/responses',
                  'https://a.test/v1/messages#','https://@a.test/v1/responses','https://a.test:0/v1/responses',
                  'https://a.test/v1/completions','https://a.test/v1/messages\n']:
            with self.assertRaises(ValueError):
                target(u)
        m={'message':{'content':'hours'}}
        for a in [dict(m,finish_reason=None),dict(m,finish_reason='tool_calls'),dict(m,delta={'content':'hours'})]:
            self.assertEqual(decode('chat',dict(choices=[a])),'note')
        self.assertEqual(decode('chat',dict(choices=[m,m])),'note')
        self.assertEqual(decode('responses',dict(status='incomplete',output_text='hours')),'note')
        self.assertEqual(decode('messages',dict(role='assistant',stop_reason='max_tokens',content=[{'type':'text','text':'hours'}])),'note')

    def test_concurrent_configs_and_limits(self):
        def task(i):
            addr=f'https://desk{i}.example.invalid/v1/chat/completions'
            c=profile(addr,'m'+str(i),'user-'+str(i))
            r=Reply({'choices':[{'message':{'content':'location'}}]})
            self.assertEqual(speech.ask_model(c,'请教一下'*128,r),'location')
            self.assertEqual(len(r.calls),1)
            host,_,_,_,_,data,headers=r.calls[0]
            self.assertEqual(host,'desk'+str(i)+'.example.invalid')
            self.assertEqual(headers['Authorization'],'Bearer user-'+str(i))
            self.assertEqual(data['model'],'m'+str(i))
            self.assertEqual(len(data['messages'][-1]['content']),360)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(task,range(24)))

    def test_first_start_explicit_only(self):
        home=str(self.home)
        with patch('builtins.input',return_value=''),redirect_stdout(StringIO()):
            self.assertEqual(start.main(['--my-ai','--home',home]),0)
        self.assertFalse(self.file.exists())
        with patch('builtins.input',return_value='1'),patch('desk.configure_ai.configure',return_value=False),redirect_stdout(StringIO()):
            self.assertEqual(start.main(['--my-ai','--home',home]),0)
        c=settings.parse(self.file.read_bytes())
        self.assertFalse(c['enable'])
        self.assertFalse(c['model']['share_text'])

    def test_no_browser_write_to_model(self):
        desk=Desk(self.home,profile(RESP),live=True,twilio=Fake())
        before=dict(desk.c['model'])
        for op in ['my-ai','configure','set-model','model','ai']:
            with self.assertRaises(settings.Problem):
                desk.owner(op,{'model':{'url':LOCAL}})
        self.assertEqual(desk.c['model'],before)
