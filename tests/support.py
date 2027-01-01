"""All fixtures are fictitious. No credentials, network or production data."""
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlencode
from desk.engine import Desk, signed
from desk.book import fresh
from desk.settings import get,validate
from desk.line import Result

OWNER='+12025550199'
CUSTOMER='+12025550142'
SID='AC'+'1'*32
CALL='CA'+'2'*32
SMS='SM'+'3'*32
LINK='https://voice.example.invalid'
TOKEN='fake-test-only-'+'x'*18

def config():
    c=get(None,False)
    c.update(billing_acknowledged=True,twilio=dict(account_sid=SID,auth_token=TOKEN,number=OWNER),
             public_origin=LINK,smtp=dict(host='mail.example.invalid',port=465,user='demo',
             password='not-a-secret',sender='desk@example.invalid'))
    return validate(c)

class Fake:
    def __init__(self):
        self.sent=[]
    def submit(self,row):
        self.sent.append(row)
        return Result("accepted",('CA' if row['channel']=='voice' else 'SM')+row['id'])

class Case(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.c=config()
        self.stamp=1800000010
        self.fake=Fake()
        self.reset()

    def reset(self):
        self.d=Desk(self.home,self.c,live=True,clock=lambda:self.stamp,twilio=self.fake)
        self.b=self.d.book
    def form(self,path,params,**kw):
        body={'AccountSid':SID,**params}
        return self.d.webhook(path,urlencode(body).encode(),kw.get("signature",
           signed(TOKEN,kw.get("url",LINK+path),body)))
    def sms(self,text,**kw):
        return self.form('/v1/sms',dict({'From':CUSTOMER,'To':OWNER,'Body':text,'MessageSid':SMS},**kw))
    def call(self,turn=0,text='',**kw):
        data=dict({'From':CUSTOMER,'To':OWNER,'Direction':'inbound','CallSid':CALL},**kw)
        if turn:
            data['SpeechResult']=text
        return self.form('/v1/voice' if not turn else '/v1/hear/'+CALL+'/'+str(turn),data)
    def draft(self,ch='sms',**kw):
        data=dict(id=fresh(),channel=ch,address='to@example.invalid' if ch=='email' else CUSTOMER,
                  subject='确认一下',body='已收到留言，尚未确认。')
        data.update(kw)
        return self.d.owner('draft',data)
    def send(self,d,**kw):
        return self.d.owner('confirm',{**d,'consent':True,'confirmed':True,'live':True,**kw})
    def receipt(self,d,status,sid=None,**kw):
        voice=d['channel']=='voice'
        f=dict(From=OWNER,To=d['address'])
        f['CallSid' if voice else 'MessageSid']=sid or ('CA' if voice else 'SM')+d['id']
        f['CallStatus' if voice else 'MessageStatus']=status
        return self.form('/v1/receipt/'+d['id'],{**f,**kw})
    def one(self):
        snap=self.b.snapshot()
        self.assertEqual(snap['total'],1)
        return snap['rows'][0]
