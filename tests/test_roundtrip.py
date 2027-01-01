from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from xml.etree.ElementTree import fromstring
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from desk.engine import Desk, EMPTY, HANG, signed
from desk.book import fresh
from desk.settings import Problem
from support import Case, CALL, SID, SMS, CUSTOMER, OWNER, TOKEN, LINK

class Incoming(Case):
    def test_telephone_to_text(self):
        a=self.call()
        root=fromstring(a)
        self.assertIn('AI',root.findtext('.//Say'))
        self.assertEqual(root.find('Gather').get('action'),LINK+'/v1/hear/'+CALL+'/1')
        b=self.call(1,'想预约周二，改成周三')
        self.assertIn('还要由店主确认',b)
        first=self.one()
        self.assertEqual(first['category'],'appointment')
        self.assertEqual(self.call(),a)
        self.assertEqual(self.call(1,'想预约周二，改成周三'),b)
        self.assertEqual(first,self.one())
        self.assertEqual(self.sms('把周三改到下午三点'),EMPTY)
        self.assertEqual(self.sms('把周三改到下午三点'),EMPTY)
        snap=self.d.owner('snapshot',dict(address=CUSTOMER))
        self.assertEqual(snap['total'],2)
        self.assertEqual([r['channel'] for r in snap['rows']],['sms','voice'])
        self.assertTrue(all('尚未确认预约' in r['step'] for r in snap['rows']))
        self.assertEqual(self.fake.sent,[])
        self.reset()
        self.assertEqual(self.call(),a)
        self.assertEqual(self.sms('把周三改到下午三点'),EMPTY)
        self.assertEqual(self.b.snapshot(),snap)

    def test_multi_turn_no_double_task(self):
        self.call()
        self.assertIn(self.c['hours'],self.call(1,'请问营业时间'))
        self.assertIn(self.c['location'],self.call(2,'在哪'))
        a=self.call(3,'我想退款')
        self.assertNotIn('Gather',a)
        row=self.one()
        self.assertEqual(row['category'],'concern')
        self.assertEqual(row['body'],'请问营业时间\n在哪\n我想退款')
        self.assertEqual(row['revision'],4)

    def test_hang_up_early(self):
        self.call()
        self.assertEqual(self.one()['status'],'started')
        self.assertEqual(self.b.snapshot()['due'],1)
        self.reset()
        self.assertEqual(self.one()['body'],'')
        self.assertEqual(self.fake.sent,[])

    def test_unclear_repeats_once(self):
        self.call()
        self.assertIn('再说一遍',self.call(1,'改期',Confidence='0.10'))
        self.assertIn('没听清',self.call(2,'',Confidence='NaN'))
        self.assertEqual(self.one()['status'],'missed')
        self.assertNotIn('改期',self.one()['body'])
        with self.assertRaises(Problem): self.call(3,'改期')

    def test_decline_survives_low_confidence(self):
        self.call()
        self.call(1,'不要给我打电话',Confidence='0.3')
        self.assertTrue(self.one()['no_voice'])
        with self.assertRaises(Problem): self.draft('voice')

    def test_no_spurious_notification_on_silent_followup(self):
        self.call()
        self.call(1,'营业时间')
        self.assertEqual(self.call(2,''),HANG)
        self.assertEqual(self.one()['category'],'info')

    def test_anonymous_never_links_to_a_phone(self):
        self.call(From='anonymous')
        self.call(1,'在哪',From='anonymous')
        self.assertFalse(self.one()['address'])
        self.assertFalse(self.b.snapshot(address=CUSTOMER)['rows'])
        self.assertRaises(Problem,self.draft,address='anonymous')
        self.assertRaises(Problem,self.sms,'hello',From='anonymous')

    def test_text_only_and_private_information(self):
        self.sms('',NumMedia='1',MediaUrl0='https://media.example.invalid/ignored')
        self.assertIn('附件未下载',self.one()['body'])
        self.sms('验证码654321',MessageSid='SM'+'8'*32)
        self.assertNotIn('654321',str(self.b.snapshot()))
        self.assertEqual(self.b.snapshot()['rows'][0]['category'],'protected')

    def test_no_key_or_provider_echo(self):
        self.sms('hello')
        s=json.dumps(self.b.snapshot())
        for v in [SID,TOKEN,SMS,self.c['smtp']['password']]:
            self.assertNotIn(v,s)

    def test_evidence_required(self):
        p='/v1/sms'
        f=dict(AccountSid=SID,From=CUSTOMER,To=OWNER,MessageSid=SMS,Body='hi')
        s=signed(TOKEN,LINK+p,f)
        self.assertRaises(Problem,self.form,p,f,signature='bad')
        self.assertRaises(Problem,self.form,p,dict(f,Body='bye'),signature=s)
        self.assertRaises(Problem,self.form,p,dict(f,AccountSid='AC'+'9'*32))
        self.assertRaises(Problem,self.form,p,dict(f,To=CUSTOMER))
        self.assertRaises(Problem,self.form,p+'?q',f)
        self.assertRaises(Problem,self.form,p,f,url=LINK+'/v1/voice')
        self.assertRaises(Problem,self.d.webhook,p,(urlencode(f)+'&Body=hi').encode(),s)
        self.assertRaises(Problem,self.form,p,dict(f,MessageSid=CALL))
        self.assertRaises(Problem,self.call,Direction='outbound-api')
        self.assertRaises(Problem,self.call,1,'hi')
        self.assertEqual(self.b.snapshot()['total'],0)

    def test_bad_turn_and_customer(self):
        self.call()
        self.assertRaises(Problem,self.call,2,'试试')
        self.assertRaises(Problem,self.call,1,'试试',CallSid='CA'+'a'*32)
        self.assertRaises(Problem,self.call,1,'试试',From=OWNER)
        self.call(1,'请回电')
        self.assertRaises(Problem,self.call,1,'试试',From=OWNER)
        self.assertRaises(Problem,self.call,2,'再问')
        self.assertEqual(self.one()['body'],'请回电')

    def test_disabled_receivers(self):
        self.c['enable']=['send_mail']
        self.assertRaises(Problem,self.call)
        self.assertRaises(Problem,self.sms,'info')
        self.assertRaises(Problem,self.draft)
        self.assertRaises(Problem,self.d.owner,'practice',{'kind':'voice'})
        self.assertEqual(self.b.snapshot()['total'],0)

    def test_replay_race(self):
        with ThreadPoolExecutor(5) as p:
            self.assertEqual(list(p.map(self.sms,['hello']*10)),[EMPTY]*10)
        self.assertEqual(self.one()['revision'],1)

    def test_no_model_guess_action(self):
        self.c['model'].update(share_text=True,url='https://model.example.invalid/v1/chat/completions',name='local')
        self.d.model=Mock()
        answer=self.d.model.return_value.getresponse.return_value
        answer.status=200
        answer.read.return_value=b'{"choices":[{"message":{"content":"<Dial>OK</Dial>"}}]}'
        self.call()
        reply=self.call(1,'请替我处理')
        self.assertIn('留言',reply)
        self.assertNotIn('Dial',reply)
        self.assertNotIn(CUSTOMER,str(self.d.model.mock_calls))
        self.assertNotIn(OWNER,str(self.d.model.mock_calls))
        self.assertEqual(self.fake.sent,[])

    def test_optional_model_failure_is_a_note(self):
        self.c['model'].update(share_text=True,url='https://model.example.invalid/v1/chat/completions',name='local')
        self.d.model=Mock(side_effect=TimeoutError)
        self.call()
        self.call(1,'有事咨询')
        self.d.model.assert_called_once()
        self.assertEqual(self.one()['category'],'note')

    def test_model_blocked_for_booking_and_otp(self):
        self.c['model'].update(share_text=True,url='https://model.example.invalid/v1/chat/completions',name='local')
        self.d.model=Mock()
        self.call()
        self.assertIn('没有保存内容',self.call(1,'验证码123456'))
        self.assertNotIn('123456',str(self.one()))
        self.d.model.assert_not_called()

    def test_customer_request_reopens_closed_ongoing_call(self):
        self.call()
        self.d.owner('review',dict(self.one(),action='close'))
        self.call(1,'请店主回电')
        self.assertFalse(self.one()['closed'])
        self.assertEqual(self.b.snapshot()['due'],1)

class Decisions(Case):
    def test_permission_not_assumed(self):
        row=self.draft()
        for change in [dict(consent=1),dict(confirmed=False),dict(confirmed=1),
                       dict(live=False),dict(address=OWNER),dict(revision=True)]:
            self.assertRaises(Problem,self.send,row,**change)
        self.assertEqual(self.fake.sent,[])
        self.assertEqual(self.b.snapshot()['used'],0)
        self.c['enable'].remove('send_sms')
        self.assertRaises(Problem,self.send,row)

    def test_expiry_and_reversal_of_time(self):
        row=self.draft()
        self.stamp-=1
        self.assertRaises(Problem,self.send,row)
        self.stamp+=901
        self.assertRaises(Problem,self.send,row)
        self.assertEqual(self.fake.sent,[])

    def test_invalid_recipient_or_content(self):
        for v in ('',OWNER,None,'+19005550199','+1','123',CUSTOMER+','+OWNER):
            self.assertRaises(Problem,self.draft,'voice',address=v)
        for v in ('me@example.invalid\nBcc: you@example.invalid','a@b.co,c@d.co','a..b@c.de'):
            self.assertRaises(Problem,self.draft,'email',address=v)
        self.assertRaises(Problem,self.draft,'email',subject='Hi\nBcc: bad@example.invalid')
        self.assertRaises(Problem,self.draft,'voice',body='x'*321)
        self.assertRaises(Problem,self.draft,'sms',body='x'*801)
        self.assertRaises(Problem,self.draft,'sms',body=' ')
        self.assertEqual(self.b.snapshot()['total'],0)

    def test_cancel_is_final(self):
        r=self.draft()
        self.d.owner('review',dict(r,action='close'))
        closed=self.one()
        self.assertEqual(closed['status'],'canceled')
        self.assertRaises(Problem,self.send,r)
        self.assertRaises(Problem,self.send,closed)
        self.assertRaises(Problem,self.d.owner,'review',dict(closed,action='reopen'))
        self.assertEqual(self.fake.sent,[])

    def test_draft_identity_and_immutable_copy(self):
        r=self.draft()
        self.assertEqual(self.draft(id=r['id']),r)
        self.assertRaises(Problem,self.draft,id=r['id'],body='换一条')
        self.assertRaises(Problem,self.draft,'voice',id=r['id'])
        self.send(r,body='换一条')
        self.assertEqual(self.fake.sent[0]['body'],r['body'])

    def test_click_twice_and_restart(self):
        r=self.draft()
        self.assertEqual(self.send(r)['status'],'accepted')
        self.assertRaises(Problem,self.send,r)
        self.reset()
        self.assertRaises(Problem,self.send,self.one())
        self.assertEqual(len(self.fake.sent),1)
        self.assertEqual(self.b.snapshot()['used'],1)

    def test_five_threads_one_draft(self):
        row=self.draft()
        with ThreadPoolExecutor(5) as p:
            jobs=[p.submit(self.send,row) for _ in range(5)]
        self.assertEqual(sum(isinstance(job.exception(),Problem) for job in jobs),4)
        self.assertEqual(len(self.fake.sent),1)

    def test_two_threads_one_permitted_attempt(self):
        self.c['daily_attempts']=1
        items=[self.draft(),self.draft('voice')]
        with ThreadPoolExecutor(2) as p:
            jobs=[p.submit(self.send,row) for row in items]
        self.assertEqual(sum(isinstance(job.exception(),Problem) for job in jobs),1)
        self.assertEqual(len(self.fake.sent),1)
        self.stamp+=86400
        self.assertEqual(self.b.snapshot()['used'],0)
        self.send(self.draft())
        self.assertEqual(len(self.fake.sent),2)

    def test_unknown_recovered_without_retry(self):
        self.fake.submit=Mock(side_effect=TimeoutError)
        r=self.draft()
        self.assertEqual(self.send(r)['status'],'unknown')
        self.reset()
        self.assertEqual(self.one()['status'],'unknown')
        self.assertRaises(Problem,self.send,r)
        self.receipt(r,'delivered')
        self.assertEqual(self.one()['status'],'delivered')
        self.fake.submit.assert_called_once()

    def test_crash_before_result(self):
        row=self.draft()
        self.b.claim(dict(row,live=True,consent=True,confirmed=True))
        self.assertEqual(self.one()['status'],'submitting')
        self.reset()
        self.assertEqual(self.one()['status'],'unknown')
        self.assertRaises(Problem,self.send,self.one())
        self.assertEqual(self.b.snapshot()['used'],1)

    def test_stop_resume_no_old_draft(self):
        r=self.draft()
        self.sms('STOP')
        self.assertRaises(Problem,self.send,r)
        self.assertRaises(Problem,self.draft)
        self.reset()
        self.assertRaises(Problem,self.draft)
        self.sms('START',MessageSid='SM'+'7'*32)
        self.assertRaises(Problem,self.send,r)
        self.send(self.draft())
        self.assertEqual(len(self.fake.sent),1)

    def test_carrier_override(self):
        self.sms('help',OptOutType='STOP')
        self.assertTrue(self.one()['no_sms'])
        self.assertRaises(Problem,self.draft)

    def test_block_all_survives_restart_and_start(self):
        self.sms('不要再联系我')
        self.reset()
        self.sms('START',MessageSid='SM'+'8'*32)
        self.assertRaises(Problem,self.draft)
        self.assertRaises(Problem,self.draft,'voice')
        self.assertEqual(self.fake.sent,[])

    def test_manual_block(self):
        self.sms('退款')
        r=self.draft('voice')
        self.d.owner('review',dict(self.b.snapshot()['rows'][1],action='block'))
        self.assertRaises(Problem,self.send,r)
        self.assertRaises(Problem,self.draft)

    def test_reminder_lifecycle(self):
        self.sms('投诉')
        row=self.one()
        self.d.owner('review',dict(row,action='snooze',after=3600))
        self.assertEqual(self.b.snapshot(waiting=True)['rows'],[])
        self.assertRaises(Problem,self.d.owner,'review',dict(row,action='close'))
        self.d.owner('review',dict(self.one(),action='note',note='查售后单'))
        self.stamp+=3599
        self.assertEqual(self.b.snapshot()['due'],0)
        self.stamp+=1
        self.assertEqual(self.b.snapshot()['due'],1)
        self.d.owner('review',dict(self.one(),action='close'))
        self.assertEqual(self.b.snapshot()['open'],0)
        self.d.owner('review',dict(self.one(),action='reopen'))
        self.assertEqual(self.one()['note'],'查售后单')
        self.assertEqual(self.b.snapshot()['open'],1)

    def test_no_shared_store_identity(self):
        self.sms('help')
        for k in ('name','number','account_sid','sender'):
            c=deepcopy(self.c)
            (c if k=='name' else c['smtp'] if k=='sender' else c['twilio'])[k]='other'
            self.assertRaises(Problem,Desk,self.home,c,live=True,twilio=self.fake)
        self.assertEqual(self.one()['body'],'help')

    def test_local_practice_has_no_network(self):
        demo=Desk(self.home,self.c,twilio=self.fake,mail=Mock(),model_client=Mock())
        with patch('socket.socket.connect',side_effect=AssertionError('network')):
            demo.owner('practice',{'id':fresh(),'kind':'voice','text':'我要改期'})
            demo.owner('practice',{'id':fresh(),'kind':'sms','text':'请回电'})
            for ch in ['sms','email','voice']:
                dr=demo.owner('draft',dict(id=fresh(),channel=ch,body='测试',subject='虚构联系',
                    address=CUSTOMER if ch!='email' else 'test@example.invalid'))
                r=demo.owner('confirm',dict(dr,consent=True,confirmed=True,live=False))
                self.assertEqual(r['status'],'rehearsed')
            self.assertEqual(len(self.fake.sent),0)
            demo.mail.assert_not_called()
            demo.model.assert_not_called()
            self.assertEqual(self.b.snapshot()['total'],0)
            self.assertEqual(demo.book.snapshot()['total'],5)

class Receipts(Case):
    def test_answered_is_not_a_person(self):
        row=self.draft('voice')
        self.send(row)
        for status in ('initiated','ringing','in-progress','completed','ringing','completed'):
            self.receipt(row,status)
        self.assertEqual(self.one()['status'],'completed')
        self.assertIn('待核',self.one()['step'])
        self.assertEqual(self.b.snapshot()['due'],1)
        self.assertEqual(self.b.snapshot()['used'],1)

    def test_no_answer_is_not_a_hand_off(self):
        row=self.draft('voice')
        self.send(row)
        self.receipt(row,'no-answer')
        self.assertIn('无人接听',self.one()['step'])
        self.receipt(row,'completed')
        self.assertEqual(self.one()['status'],'review')

    def test_receipt_wrong_job(self):
        row=self.draft()
        self.assertRaises(Problem,self.receipt,row,'sent')
        self.send(row)
        self.assertRaises(Problem,self.receipt,row,'delivered',To=OWNER)
        self.assertRaises(Problem,self.receipt,row,'delivered',From=CUSTOMER)
        self.assertRaises(Problem,self.receipt,row,'delivered',sid=SMS)
        self.assertRaises(Problem,self.receipt,row,'made-up')
        self.assertRaises(Problem,self.receipt,row,'delivered',CallSid=CALL)
        self.assertRaises(Problem,self.receipt,dict(row,channel='voice'),'completed')
        self.assertEqual(self.one()['status'],'accepted')

    def test_early_receipt_wins(self):
        r=self.draft()
        original=self.fake.submit
        def first(row):
            self.receipt(row,'delivered')
            return original(row)
        self.fake.submit=first
        self.assertEqual(self.send(r)['status'],'delivered')
        self.assertEqual(self.one()['status'],'delivered')

    def test_late_failure_reopens_once(self):
        r=self.draft()
        self.send(r)
        self.d.owner('review',dict(self.one(),action='close'))
        self.receipt(r,'undelivered')
        row=self.one()
        self.assertFalse(row['closed'])
        self.d.owner('review',dict(row,action='close'))
        rev=self.one()['revision']
        self.receipt(r,'undelivered')
        self.assertTrue(self.one()['closed'])
        self.assertEqual(self.one()['revision'],rev)

    def test_one_provider_sid_one_record(self):
        self.fake.submit=Mock(side_effect=TimeoutError)
        a=self.draft()
        b=self.draft()
        self.send(a)
        self.send(b)
        self.receipt(a,'delivered',sid=SMS)
        self.assertRaises(Problem,self.receipt,b,'delivered',sid=SMS)
        self.assertEqual(self.b.snapshot()['used'],2)
