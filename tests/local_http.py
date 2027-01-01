"""Only loopback. Opt in with --test-http. No actual communication account."""
import http.client
import json
import threading
import tempfile
from pathlib import Path
from unittest.mock import patch
import start
from desk import settings
from urllib.parse import urlencode
from xml.etree import ElementTree
from desk.web import Local
from desk.engine import signed
from support import Case,OWNER,CUSTOMER,LINK,TOKEN,SID,SMS,CALL

class Loopback(Case):
    def setUp(self):
        super().setUp()
        self.owner=Local(0,self.d)
        self.hook=Local(0,self.d,owner=False)
        for s in [self.owner,self.hook]:
            self.assertEqual(s.server_address[0],'127.0.0.1')
            self.addCleanup(s.server_close)
            threading.Thread(target=s.serve_forever,args=(0.02,),daemon=True).start()
            self.addCleanup(s.shutdown)
        self.auth={'Origin':self.owner.origin,'Authorization':'Bearer '+self.owner.key,
                   'Content-Type':'application/json'}

    def send_http(self,listener,path,method='GET',headers=None,body=None):
        c=http.client.HTTPConnection('127.0.0.1',listener.server_port,timeout=4)
        try:
            c.request(method,path,body,headers or {})
            r=c.getresponse()
            code=r.status
            head=dict(r.getheaders())
            self.assertEqual(head.get('Cache-Control'),'no-store')
            self.assertNotIn('Access-Control-Allow-Origin',head)
            return code,r.read()
        finally:
            c.close()

    def hook_http(self,path,params,**changes):
        form=dict(AccountSid=SID,**params)
        headers={'X-Twilio-Signature':signed(TOKEN,LINK+path,form),
                 'Content-Type':'application/x-www-form-urlencoded','Host':'voice.example.invalid'}
        return self.send_http(self.hook,path,'POST',dict(headers,**changes),urlencode(form).encode())
    def post(self,op,data,**kw):
        return self.send_http(self.owner,'/api/'+op,'POST',dict(self.auth,**kw),json.dumps(data).encode())

    def test_two_listeners(self):
        for p in ['/','/app.js','/style.css']:
            status,body=self.send_http(self.owner,p)
            self.assertEqual(status,200)
            self.assertNotIn(self.owner.key.encode(),body)
            self.assertEqual(self.send_http(self.hook,p)[0],404)
        self.assertEqual(self.send_http(self.hook,'/api/snapshot','POST',self.auth,b'{}')[0],404)
        self.assertEqual(self.send_http(self.owner,'/v1/sms','POST',self.auth,b'{}')[0],409)
        for p in ['/config.json','/example.json','/desk.sqlite3','/data','/api/snapshot']:
            self.assertEqual(self.send_http(self.owner,p)[0],404)
        self.assertIsNone(self.hook.key)

    def test_owner_access(self):
        self.assertEqual(self.post('snapshot',{})[0],200)
        for diff in [{'Origin':LINK},{'Origin':'null'},{'Authorization':''},{'Host':'x.example.invalid'}]:
            self.assertEqual(self.post('snapshot',{},**diff)[0],403)
        self.assertEqual(self.post('snapshot',{},**{'Content-Type':'text/plain'})[0],409)
        self.assertEqual(self.post('practice',dict(kind='sms'))[0],409)

    def test_sms_loop(self):
        msg=dict(To=OWNER,From=CUSTOMER,Body='我想改预约',MessageSid=SMS)
        self.assertEqual(self.hook_http('/v1/sms',msg,**{'X-Twilio-Signature':'invalid'}),(403,b''))
        self.assertEqual(self.hook_http('/v1/sms',msg,**{'Content-Type':'application/json'}),(403,b''))
        self.assertEqual(self.b.snapshot()['total'],0)
        for _ in range(2): self.assertEqual(self.hook_http('/v1/sms',msg),(200,b'<Response />'))
        snap=json.loads(self.post('snapshot',{})[1])
        self.assertEqual(snap['total'],1)
        self.assertEqual(snap['rows'][0]['body'],msg['Body'])
        self.assertEqual(self.fake.sent,[])

    def test_phone_loop(self):
        msg=dict(To=OWNER,From=CUSTOMER,Direction='inbound',CallSid=CALL)
        status,answer=self.hook_http('/v1/voice',msg)
        self.assertEqual(status,200)
        target=ElementTree.fromstring(answer).find('Gather').get('action')
        self.assertEqual(target,LINK+'/v1/hear/'+CALL+'/1')
        status,answer=self.hook_http(target[len(LINK):],dict(msg,SpeechResult='几点开门'))
        self.assertEqual(status,200)
        self.assertIn(self.c['hours'],answer.decode())
        self.assertEqual(self.one()['category'],'info')

    def test_owner_to_receipt(self):
        r=self.draft()
        request=dict(id=r['id'],revision=r['revision'],address=CUSTOMER,
                     consent=True,confirmed=True,live=True)
        self.assertEqual(self.post('confirm',request)[0],200)
        self.assertEqual(self.post('confirm',request)[0],409)
        data=dict(To=CUSTOMER,From=OWNER,MessageSid='SM'+r['id'],MessageStatus='delivered')
        for _ in range(2):
            self.assertEqual(self.hook_http('/v1/receipt/'+r['id'],data),(204,b''))
        self.assertEqual(len(self.fake.sent),1)
        self.assertEqual(self.one()['status'],'delivered')

    def test_message_stop_during_call_correction(self):
        person=dict(To=OWNER,From=CUSTOMER,Direction='inbound',CallSid=CALL)
        self.assertEqual(self.hook_http('/v1/voice',person)[0],200)
        path='/v1/hear/'+CALL+'/'
        code,answer=self.hook_http(path+'1',dict(person,SpeechResult='想预约周二'))
        self.assertEqual(code,200)
        self.assertEqual(ElementTree.fromstring(answer).find('Gather').get('action'),LINK+path+'2')
        for _ in range(2):
            self.assertEqual(self.hook_http('/v1/sms',dict(To=OWNER,From=CUSTOMER,MessageSid=SMS,Body='STOP')),(200,b'<Response />'))
            self.assertEqual(self.hook_http(path+'2',dict(person,SpeechResult='说错了，改到周三'))[0],200)
        code,data=self.post('snapshot',{})
        self.assertEqual(code,200)
        records=json.loads(data)['rows']
        self.assertEqual(len(records),2)
        self.assertTrue(all(row['no_sms'] for row in records))
        voice,=[row for row in records if row['channel']=='voice']
        self.assertIn('周三',voice['body'])
        self.assertIn('尚未确认',voice['step'])
        self.assertEqual(self.fake.sent,[])

    def test_outbound_voice_simulated_leg_and_reply(self):
        code,data=self.post('draft',dict(id='b'*32,channel='voice',address=CUSTOMER,body='本周营业时间已更新'))
        self.assertEqual(code,200)
        row=json.loads(data)
        request=dict(id=row['id'],revision=row['revision'],address=CUSTOMER,consent=True,confirmed=True,live=True)
        self.assertEqual(self.post('confirm',request)[0],200)
        self.assertEqual(self.post('confirm',request)[0],409)
        call=dict(To=CUSTOMER,From=OWNER,CallSid='CA'+row['id'],Direction='outbound-api')
        receipt='/v1/receipt/'+row['id']
        for st in ['ringing','in-progress']:
            self.assertEqual(self.hook_http(receipt,dict(call,CallStatus=st)),(204,b''))
            self.assertFalse(self.one()['closed'])
        code,reply=self.hook_http('/v1/choice/'+row['id'],dict(call,Digits='1'))
        self.assertEqual(code,200)
        self.assertIn('营业时间已更新',reply.decode())
        for _ in range(2):
            self.assertEqual(self.hook_http('/v1/reply/'+row['id'],dict(call,SpeechResult='不要再打电话'))[0],200)
            self.assertEqual(self.hook_http(receipt,dict(call,CallStatus='completed')),(204,b''))
        record=json.loads(self.post('snapshot',{})[1])['rows'][0]
        self.assertEqual(record['reply_kind'],'preference')
        self.assertTrue(record['no_voice'])
        self.assertFalse(record['closed'])
        self.assertEqual(len(self.fake.sent),1)

    def test_single_mail_submission_and_uncertain_result(self):
        from unittest.mock import Mock
        self.d.mail=Mock()
        self.d.mail.return_value.send_message.side_effect=TimeoutError
        code,data=self.post('draft',dict(id='c'*32,channel='email',address='owner@example.invalid',
                                         body='Just checking our hours.',subject='Question'))
        self.assertEqual(code,200)
        request=dict(json.loads(data),consent=True,confirmed=True,live=True)
        self.assertEqual(self.post('confirm',request)[0],200)
        self.assertEqual(self.post('confirm',request)[0],409)
        row=self.one()
        self.assertEqual(row['status'],'unknown')
        self.assertFalse(row['closed'])
        self.assertIn('切勿重发',row['step'])
        self.d.mail.return_value.send_message.assert_called_once()
        self.assertEqual(self.fake.sent,[])

    def test_taken_callback_port_keeps_new_shop_empty(self):
        # A second shop accidentally chooses the running shop's callback port.
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'config.json'
            p.write_text(json.dumps(self.c),encoding="utf-8")
            p.chmod(0o600)
            with patch.object(start,"Desk",side_effect=AssertionError("book opened")),self.assertRaisesRegex(settings.Problem,"--hooks"):
                start.main(["--home",root,"--live","--hooks",str(self.hook.server_port)])
            self.assertFalse((p.parent/"desk.sqlite3").exists())
            self.assertEqual(self.send_http(self.owner,'/')[0],200)

    def test_taken_owner_port_releases_callback_port(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'config.json'
            p.write_text(json.dumps(self.c),encoding="utf-8")
            p.chmod(0o600)
            with Local(0,self.d,owner=False) as spare:
                port=spare.server_port
            with patch.object(start,"Desk",side_effect=AssertionError("book opened")),self.assertRaisesRegex(settings.Problem,"--port"):
                start.main(["--home",root,"--live","--hooks",str(port),"--port",str(self.owner.server_port)])
            self.assertFalse((p.parent/"desk.sqlite3").exists())
            with Local(port,self.d,owner=False) as reopened:
                self.assertEqual(reopened.server_port,port)
            self.assertEqual(self.send_http(self.owner,'/')[0],200)
