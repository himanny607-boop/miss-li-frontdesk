from xml.etree.ElementTree import fromstring
from unittest.mock import Mock
from desk.engine import HANG
from desk.settings import Problem
from desk.speech import pickup
from support import Case,CALL,CUSTOMER,OWNER,LINK

class Choice(Case):
    def setUp(self):
        super().setUp()
        self.msg='这是一条普通门店通知，<Dial>请留意</Dial>。'
        self.row=self.draft('voice',body=self.msg)
        self.sid='CA'+self.row['id']

    def leg(self,kind='choice',**kw):
        f=dict(CallSid=self.sid,From=OWNER,To=CUSTOMER,Direction='outbound-api')
        return self.form('/v1/'+kind+'/'+self.row['id'],dict(f,**kw))

    def test_no_content_on_answer(self):
        doc=fromstring(pickup(self.c,self.row['id']))
        self.assertNotIn('普通门店通知',doc.findtext('.//Say'))
        self.assertEqual(doc.find('Gather').get('timeout'),'7')
        self.assertIsNone(doc.find('.//Dial'))
        self.assertIsNone(doc.find('.//Record'))
        self.assertEqual(doc.find('Gather').get('numDigits'),'1')

    def test_voicemail(self):
        self.send(self.row)
        self.assertEqual(self.leg(),HANG)
        self.assertEqual(self.leg(Digits='1'),HANG)
        self.receipt(self.row,'completed')
        r=self.one()
        self.assertEqual(r['choice'],'skip')
        self.assertEqual(r['reply'],'')
        self.assertEqual(r['status'],'completed')
        self.assertFalse(r['closed'])
        self.assertEqual(self.b.snapshot()['due'],1)

    def test_ivr_or_wrong_key(self):
        self.send(self.row)
        self.assertEqual(self.leg(Digits='3'),HANG)
        self.assertRaises(Problem,self.leg,'reply',SpeechResult='更新')
        self.assertEqual(self.one()['choice'],'skip')

    def test_refusal(self):
        self.send(self.row)
        a=self.leg(Digits='9')
        self.assertNotIn('普通门店通知',a)
        self.assertIn('联系偏好',a)
        before=self.one()
        self.assertTrue(before['no_voice'])
        self.reset()
        self.assertEqual(self.leg(Digits='9'),a)
        self.assertEqual(self.leg(Digits='1'),HANG)
        self.assertEqual(self.one(),before)
        self.assertRaises(Problem,self.draft,'voice')
        self.assertEqual(len(self.fake.sent),1)

    def test_full_conversation_and_restart(self):
        self.send(self.row)
        a=self.leg(Digits='1')
        doc=fromstring(a)
        self.assertEqual(doc.findtext('Say'),self.msg)
        self.assertIsNone(doc.find('.//Dial'))
        self.assertEqual(doc.find('Gather').get('action'),LINK+'/v1/reply/'+self.row['id'])
        self.assertEqual(doc.find('Gather').get('input'),'speech')
        self.assertIn('转成文字',doc.findall('Say')[1].text)
        r=self.one()
        self.assertEqual(self.leg(Digits='1'),a)
        self.assertEqual(self.one(),r)
        self.reset()
        self.assertIn('还要由店主确认',self.leg('reply',SpeechResult='帮我改到周五'))
        r=self.one()
        self.assertEqual(r['reply'],'帮我改到周五')
        self.assertEqual(r['reply_kind'],'appointment')
        self.assertEqual(self.leg('reply',SpeechResult='帮我改到周二'),HANG)
        self.assertEqual(self.leg(Digits='1'),HANG)
        self.assertEqual(self.one(),r)
        self.receipt(self.row,'completed')
        self.assertEqual(self.b.snapshot()['due'],1)
        self.assertIn('新回复',self.one()['step'])
        self.assertEqual(len(self.fake.sent),1)

    def test_unrecognized_or_private_reply(self):
        self.send(self.row)
        self.leg(Digits='1')
        r=self.leg('reply',SpeechResult='验证码 123456')
        self.assertIn('没有保存内容',r)
        self.assertNotIn('123456',str(self.one()))

    def test_gate_uses_original_route(self):
        self.assertRaises(Problem,self.leg,Digits='1')
        self.send(self.row)
        for wrong in [dict(Direction='inbound'),dict(From=CUSTOMER),dict(To=OWNER),dict(CallSid=CALL)]:
            self.assertRaises(Problem,self.leg,Digits='1',**wrong)
        self.assertRaises(Problem,self.leg,'reply',SpeechResult='别联系我')
        self.assertFalse(self.one()['no_contact'])
        self.assertNotIn('choice',self.one())

    def test_expired_or_blocked(self):
        self.send(self.row)
        self.stamp+=900
        self.assertEqual(self.leg(Digits='1'),HANG)
        self.assertEqual(self.one()['choice'],'skip')

    def test_no_message_after_preference_change(self):
        self.send(self.row)
        self.sms('别再联系我了')
        self.assertEqual(self.leg(Digits='1'),HANG)
        self.assertRaises(Problem,self.draft,'voice')

    def test_reply_changes_permission(self):
        self.send(self.row)
        self.leg(Digits='1')
        self.leg('reply',SpeechResult='以后别再给我打电话')
        self.assertTrue(self.one()['no_voice'])
        self.assertRaises(Problem,self.draft,'voice')

    def test_completed_before_choice(self):
        self.send(self.row)
        self.receipt(self.row,'completed')
        self.assertEqual(self.leg(Digits='1'),HANG)

    def test_caller_pressed_before_api_returned(self):
        real=self.fake.submit
        def simulate(row):
            answer=self.leg(Digits='1')
            self.assertIn('普通门店通知',answer)
            return real(row)
        self.fake.submit=simulate
        self.send(self.row)
        self.assertEqual(self.one()['choice'],'listen')
        self.assertEqual(len(self.fake.sent),1)

    def test_private_outbound_blocked(self):
        self.assertRaises(Problem,self.draft,'voice',body='验证码 123456')
        self.assertEqual(self.fake.sent,[])

    def test_demo_two_sided(self):
        from desk.engine import Desk
        from desk.book import fresh
        demo=Desk(self.home,self.c)
        r=demo.owner('draft',dict(id=fresh(),channel='voice',address=CUSTOMER,body='下午营业'))
        demo.owner('confirm',dict(r,consent=True,confirmed=True,live=False))
        a=demo.owner('practice',dict(kind='pickup',id=r['id'],digit='1'))
        self.assertIn('下午营业',a['answer'])
        demo.owner('practice',dict(kind='reply',id=r['id'],text='帮我预约下午'))
        b=demo.book.snapshot()
        self.assertEqual(b['total'],1)
        self.assertEqual(b['rows'][0]['status'],'rehearsed')
        self.assertEqual(b['rows'][0]['reply'],'帮我预约下午')
        self.assertEqual(self.fake.sent,[])
        self.assertRaises(Problem,self.d.owner,'practice',dict(kind='pickup',id=r['id'],digit='1'))

    def test_spoken_stop_is_not_sms(self):
        self.send(self.row)
        self.leg(Digits='1')
        self.leg('reply',SpeechResult='Stop.')
        row=self.one()
        self.assertTrue(row['no_voice'])
        self.assertFalse(row['no_sms'])

    def test_low_confidence(self):
        self.send(self.row)
        self.leg(Digits='1')
        self.leg('reply',SpeechResult='改时间',Confidence='0.32')
        self.assertEqual(self.one()['reply_kind'],'unclear')
        self.assertNotIn('改时间',self.one()['reply'])
