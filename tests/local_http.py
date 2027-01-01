"""Only loopback. Opt in with --test-http. No actual communication account."""
import http.client
import json
import threading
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
