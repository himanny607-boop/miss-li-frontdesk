import io
import json
import smtplib
import ssl
from urllib import error
from urllib.parse import parse_qs
from xml.etree import ElementTree
from unittest.mock import Mock,MagicMock

from desk.line import Client,Result,receipt_url
from desk.transport import submit_email,is_address
from support import Case,SMS,CALL,SID,TOKEN,LINK,OWNER,CUSTOMER

class Twilio(Case):
    def setUp(self):
        super().setUp()
        self.opener=MagicMock()
        self.d.twilio=Client(self.c,self.opener)
        self.fixture=dict(to=CUSTOMER,account_sid=SID,sid=SMS,status='queued')
        self.fixture['from']=OWNER
        self.reply=self.opener.open.return_value.__enter__.return_value
        self.response()

    def response(self,**change):
        self.reply.read.return_value=json.dumps(dict(self.fixture,**change)).encode()

    def request(self):
        self.opener.open.assert_called_once()
        req=self.opener.open.call_args.args[0]
        self.assertEqual(req.get_method(),'POST')
        self.assertTrue(req.get_header('Authorization').startswith('Basic '))
        self.assertNotIn(TOKEN,req.full_url)
        self.assertNotIn(TOKEN,req.data.decode())
        return req.full_url,parse_qs(req.data.decode())

    def test_sms(self):
        b="下午三点 & Thursday? Sí."
        r=self.draft(body=b)
        self.assertEqual(self.send(r)['status'],'accepted')
        url,f=self.request()
        self.assertEqual(url,'https://api.twilio.com/2010-04-01/Accounts/'+SID+'/Messages.json')
        self.assertEqual(f,dict(From=[OWNER],To=[CUSTOMER],Body=[b],
                               StatusCallback=[LINK+'/v1/receipt/'+r['id']]))
        self.receipt(r,'sent',sid=SMS)
        self.assertEqual(self.one()['status'],'sent')

    def test_voice_is_text_only(self):
        self.response(sid=CALL)
        b='<Dial>example</Dial> & 确认一下'
        r=self.draft('voice',body=b)
        self.assertEqual(self.send(r)['status'],'queued')
        url,f=self.request()
        self.assertTrue(url.endswith('/Calls.json'))
        self.assertEqual(f['StatusCallbackEvent'],['initiated','ringing','answered','completed'])
        self.assertEqual(f['StatusCallbackMethod'],['POST'])
        self.assertEqual(f['StatusCallback'],[LINK+'/v1/receipt/'+r['id']])
        root=ElementTree.fromstring(f['Twiml'][0])
        self.assertIsNone(root.find('.//Dial'))
        self.assertEqual(root.find('Gather').get('input'),'dtmf')
        self.assertEqual(root.find('Gather').get('action'),LINK+'/v1/choice/'+r['id'])
        self.assertNotIn(b,root.findtext('.//Say'))
        self.assertIn('AI',root.findtext('.//Say'))
        self.assertEqual(root.find('.//Say').get('voice'),'Polly.Zhiyu')
        reply=self.form('/v1/choice/'+r['id'],dict(CallSid=CALL,From=OWNER,To=CUSTOMER,
                                                   Direction='outbound-api',Digits='1'))
        self.assertNotIn('<Dial>',reply)
        self.assertIn(b,ElementTree.fromstring(reply).findtext('Say'))
        self.assertIsNotNone(root.find('Hangup'))

    def test_correlated_only(self):
        for bad in (dict(sid=CALL),dict(status=''),dict(status='mystery'),dict(to=OWNER),{'from':CUSTOMER},
                    dict(uri='https://elsewhere.example.invalid/x'),
                    dict(account_sid='AC'+'f'*32)):
            self.response(**bad)
            self.assertEqual(self.d.twilio.submit(self.draft()).state,'unknown')

    def test_unreadable_result(self):
        for response in (b'{}',b'null',b'?',b'',b' '*65537):
            self.reply.read.return_value=response
            self.assertEqual(self.d.twilio.submit(self.draft()).state,'unknown')

    def test_explicit_failure(self):
        self.response(status='failed',error_code=21610)
        self.assertEqual(self.send(self.draft())['status'],'failed')
        self.assertEqual(self.b.snapshot()['used'],1)

    def test_no_retries_on_http_error(self):
        for code,status in [(301,'unknown'),(307,'unknown'),(400,'rejected'),(429,'rejected'),
                            (408,'unknown'),(500,'unknown'),(503,'unknown')]:
            self.opener.open.side_effect=error.HTTPError('https://example.invalid/',code,'',{},
                    io.BytesIO(b'{"code": 20003, "message":"private"}'))
            outcome=self.d.twilio.submit(self.draft())
            self.assertEqual(outcome.state,status)
            self.assertEqual(outcome.code,20003)
            self.assertNotIn('private',repr(outcome))
        self.assertEqual(self.opener.open.call_count,7)

    def test_interruption_does_not_retry(self):
        self.opener.open.side_effect=TimeoutError
        self.assertEqual(self.send(self.draft())['status'],'unknown')
        self.opener.open.assert_called_once()

    def test_bad_tls_no_fallback(self):
        self.opener.open.side_effect=error.URLError(ssl.SSLCertVerificationError())
        self.assertEqual(self.send(self.draft())['status'],'failed')
        self.opener.open.assert_called_once()

    def test_receipt_path(self):
        path='/2010-04-01/Accounts/'+SID+'/Calls/'+CALL+'.json'
        self.assertEqual(receipt_url(SID,'call',path),'https://api.twilio.com'+path)
        for value in (path+'/',path+'?x',path.replace(CALL,SMS),path.replace(SID,'AC'+'2'*32),
                      'https://elsewhere.example.invalid'+path):
            self.assertRaises(ValueError,receipt_url,SID,'call',value)

class Mail(Case):
    def setUp(self):
        super().setUp()
        self.d.mail=Mock()
        self.srv=self.d.mail.return_value
        self.srv.send_message.return_value={}

    def test_local_mail_one_recipient(self):
        r=self.draft('email',subject='明天有空吗',body='请确认时间\n谢谢。')
        result=self.send(r)
        self.assertEqual(result['status'],'accepted')
        self.assertIn('未证实送达',self.one()['step'])
        ctx=self.d.mail.call_args.kwargs['context']
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode,ssl.CERT_REQUIRED)
        self.srv.login.assert_called_once()
        self.srv.send_message.assert_called_once()
        data=self.srv.send_message.call_args
        self.assertEqual(data.kwargs['to_addrs'],[r['address']])
        self.assertEqual(data.kwargs['from_addr'],self.c['smtp']['sender'])
        m=data.args[0]
        self.assertEqual(m['Message-ID'],'<'+r['id']+'@example.invalid>')
        self.assertEqual(m['Subject'],r['subject'])
        self.assertEqual(m.get_content().strip(),r['body'])
        self.assertIsNone(m['Cc'])
        self.assertIsNone(m['Bcc'])
        self.assertFalse(m.is_multipart())

    def test_refused(self):
        self.srv.send_message.side_effect=smtplib.SMTPRecipientsRefused({})
        self.assertEqual(self.send(self.draft('email'))['status'],'failed')

    def test_tls_failure(self):
        self.d.mail.side_effect=ssl.SSLCertVerificationError()
        self.assertEqual(self.send(self.draft('email'))['status'],'failed')
        self.srv.send_message.assert_not_called()

    def test_auth_failure(self):
        self.srv.login.side_effect=smtplib.SMTPAuthenticationError(535,b'private')
        self.assertEqual(self.send(self.draft('email'))['status'],'failed')
        self.srv.send_message.assert_not_called()
        self.srv.close.assert_called_once()

    def test_uncertain_disconnect(self):
        self.srv.send_message.side_effect=smtplib.SMTPServerDisconnected()
        self.assertEqual(self.send(self.draft('email'))['status'],'unknown')
        self.srv.send_message.assert_called_once()

    def test_after_accept_disconnect(self):
        self.srv.quit.side_effect=TimeoutError
        self.assertEqual(self.send(self.draft('email'))['status'],'accepted')
        self.srv.send_message.assert_called_once()

    def test_headers(self):
        for addr in ['a@b.co,me@c.co','a\nb@c.co','a@b.c\r\nBCC: x@example.invalid','A <a@b.co>',
                     '无效@example.invalid','x@-domain.invalid','a@b','x@b..co','a'*65+'@test.co']:
            self.assertFalse(is_address(addr))
        for s in ['Hi\r\nBcc: secret@fake.invalid','\tHi','',None]:
            self.assertEqual(submit_email(self.c['smtp'],'test@example.invalid',s,'message',
                                         '<a@example.invalid>',self.d.mail),'failed')
            self.d.mail.assert_not_called()
