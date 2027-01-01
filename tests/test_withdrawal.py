"""Fictitious contacts only. Exercise signed intake and delayed callbacks offline."""
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

import start

from desk import speech
from desk.engine import HANG
from desk.settings import Problem
from support import Case, CUSTOMER, OWNER


class Withdrawal(Case):
    def leg(self, row, route='choice', **params):
        data=dict(CallSid='CA'+row['id'], From=OWNER, To=CUSTOMER, Direction='outbound-api')
        return self.form('/v1/'+route+'/'+row['id'],dict(data,**params))

    def test_refusals_and_negations(self):
        groups={
            'all':('请停止一切联系', '唔好再聯絡我', 'Never contact me again',
                   'No me vuelvan a contactar', 'Do not text or call me', '我撤回联系授权'),
            'voice':('我不想再接你们的电话', '唔好再打嚟', 'No vuelvan a llamarme',
                     'Please never call me again', 'Do not stop texting me, but stop calling me.',
                     '不要再打电话，发短信就好', 'I revoke my consent to receive calls',
                     '我收返電話聯絡嘅授權'),
            'sms':('退訂', '唔好再發短訊', 'Quiero darme de baja', 'Please stop messaging me',
                   'Retiro mi consentimiento para recibir mensajes','No me vuelvan a enviar mensajes'),
            '':('我不想退订', '唔係叫你唔好聯絡我', "I don't want to unsubscribe",
                'Do not stop calling me', 'No quiero darme de baja', 'No dejen de llamarme',
                'Do not send my order today', '我只是要取消预约', '别帮我退订', '我不是要退订',
                '唔係想退訂', 'Please stop sending my package', 'I never said do not call me'),
        }
        for expected,lines in groups.items():
            for text in lines:
                with self.subTest(text=text):
                    self.assertEqual(speech.preference(text),expected)

    def test_unsubscribe_then_old_start_and_draft_retries(self):
        self.sms('START')
        old=self.draft()
        self.sms('STOP',MessageSid='SM'+'6'*32)
        self.reset()
        self.sms('START')
        self.assertRaises(Problem,self.send,old)
        self.assertRaises(Problem,self.draft)
        self.sms('START',MessageSid='SM'+'7'*32)
        self.assertRaises(Problem,self.send,old)
        self.send(self.draft())
        self.assertEqual(len(self.fake.sent),1)

    def test_voice_requires_both_owner_checks_even_after_restart(self):
        row=self.draft('voice')
        self.reset()
        for key in ('consent','confirmed'):
            for value in (None,False,1,'true'):
                self.assertRaises(Problem,self.send,row,**{key:value})
        self.c['enable'].remove('place_calls')
        self.assertRaises(Problem,self.send,row)
        self.assertEqual(self.fake.sent,[])
        self.assertEqual(self.b.snapshot()['used'],0)

    def test_old_and_new_drafts_blocked_after_replayed_withdrawal(self):
        rows=[self.draft(),self.draft('voice')]
        self.sms('一般咨询')
        self.sms('No me vuelvan a contactar')
        self.reset()
        self.sms('START')
        self.sms('START',MessageSid='SM'+'6'*32)
        for row in rows:
            self.assertRaises(Problem,self.send,row)
            self.assertRaises(Problem,self.draft,row['channel'])
        self.assertEqual(self.fake.sent,[])

    def test_private_withdrawal_never_classified(self):
        self.c['model'].update(share_text=True,url='https://model.example.invalid/chat/completions',name='test')
        self.d.model=Mock(side_effect=TimeoutError)
        self.call()
        self.call(1,'蓝风车，请撤回刚才的留言')
        self.d.model.assert_not_called()
        self.assertNotIn('蓝风车',str(self.one()))
        for text in ('請刪走頭先嗰句','Please forget what I just said','Borre mi mensaje',
                     'No lo compartan con nadie'):
            with self.subTest(text=text):
                self.assertTrue(speech.private_request(text))
        self.draft('voice')  # Withholding a message alone is not a no-contact instruction.
        self.assertFalse(speech.private_request('请撤回刚才的预约'))

    def test_old_and_new_voice_text_rechecked_before_disclosure(self):
        body='请撤回刚才的留言'
        # Simulate a draft and an attempted call saved under an earlier, narrower rule.
        with patch('desk.book.protected',return_value=False):
            old=self.draft('voice',body=body)
            pending=self.draft('voice',body=body)
            self.send(pending)
        self.reset()
        self.assertRaises(Problem,self.draft,'voice',body=body)
        self.assertRaises(Problem,self.send,old)
        self.assertEqual(self.leg(pending,Digits='1'),HANG)
        self.assertEqual(len(self.fake.sent),1)

    def test_private_retry_after_refusal_masks_prior_turn(self):
        self.call()
        self.call(1,'蓝风车，想预约周三')
        self.call(2,'别给我打电话')
        self.call(2,'请保密')
        self.reset()
        row=self.one()
        self.assertNotIn('蓝风车',str(row))
        self.assertTrue(row['no_voice'])
        self.assertNotIn('Gather',self.call(1,'蓝风车，想预约周三'))
        self.call(2,'请保密')
        self.assertEqual(self.one(),row)

    def test_paused_voice_can_receive_stop_and_final_receipt_only(self):
        row=self.draft('voice')
        self.send(row)
        self.c['enable'].remove('place_calls')
        self.reset()
        self.assertEqual(self.leg(row,Digits='1'),HANG)
        self.assertRaises(Problem,self.leg,row,Digits='9',To=OWNER)
        self.assertFalse(self.one()['no_voice'])
        self.leg(row,Digits='9')
        self.receipt(row,'completed')
        self.c['enable'].append('place_calls')
        self.reset()
        self.assertEqual(self.one()['status'],'completed')
        self.assertTrue(self.one()['no_voice'])
        self.assertEqual(self.leg(row,Digits='1'),HANG)
        self.assertRaises(Problem,self.draft,'voice')
        self.assertEqual(len(self.fake.sent),1)

    def test_paused_spoken_opt_out_after_listen(self):
        row=self.draft('voice')
        self.send(row)
        self.leg(row,Digits='1')
        self.c['enable'].remove('place_calls')
        self.assertEqual(self.leg(row,'reply',SpeechResult='蓝风车'),HANG)
        self.assertNotIn('蓝风车',str(self.one()))
        self.leg(row,'reply',SpeechResult='不要联系我')
        self.assertTrue(self.one()['no_contact'])

    def test_line_answer_and_no_answer_conflict_in_either_order(self):
        for states in (('in-progress','no-answer'),('busy','answered')):
            row=self.draft('voice')
            self.send(row)
            for status in (*states,'ringing'):
                self.receipt(row,status)
            with self.subTest(states=states):
                record=next(r for r in self.b.snapshot()['rows'] if r['id']==row['id'])
                self.assertEqual(record['status'],'review')
                self.assertEqual(self.leg(row,Digits='1'),HANG)

    def test_no_answer_after_keypress_needs_review(self):
        row=self.draft('voice')
        self.send(row)
        self.leg(row,Digits='1')
        self.receipt(row,'no-answer')
        self.assertEqual(self.one()['status'],'review')
        self.assertEqual(self.leg(row,Digits='1'),HANG)
        self.assertEqual(self.b.snapshot()['used'],1)

    def test_late_stop_key_after_busy_still_blocks(self):
        row=self.draft('voice')
        self.send(row)
        self.receipt(row,'busy')
        self.leg(row,Digits='9')
        self.assertTrue(self.one()['no_voice'])
        self.assertEqual(self.one()['status'],'review')
        record=self.one()
        self.leg(row,Digits='9')
        self.assertEqual(record,self.one())

    def test_privacy_retry_does_not_lose_inflight_stop(self):
        self.call()
        self.call(1,'蓝风车，想预约周三')
        self.call(1,'请保密')
        self.assertEqual(self.call(1,'蓝风车，想预约周三'),HANG)
        self.call(2,'别再联系我')
        self.assertTrue(self.one()['no_contact'])
        self.assertNotIn('蓝风车',str(self.one()))

    def test_refusal_at_end_of_oversized_message(self):
        self.sms('a'*4001+' 请保密，别再给我发短信')
        self.assertTrue(self.one()['no_sms'])
        self.assertNotIn('aaaa',self.one()['body'])

    def test_multiline_low_confidence_refusal(self):
        self.call()
        self.call(1,'蓝风车\nDo not call me',Confidence='0.1')
        self.assertTrue(self.one()['no_voice'])
        self.assertNotIn('蓝风车',str(self.one()))

    def test_stop_overrides_resubscription_on_same_id(self):
        self.sms('START')
        self.sms('STOP')
        self.assertTrue(self.one()['no_sms'])
        self.assertNotIn('重新订阅',self.one()['body'])
        before=self.one()
        self.sms('START')
        self.sms('STOP')
        self.assertEqual(before,self.one())

    def test_privacy_after_stop_key_removes_outbound_reply(self):
        row=self.draft('voice')
        self.send(row)
        self.leg(row,Digits='1')
        self.leg(row,'reply',SpeechResult='蓝风车')
        self.leg(row,Digits='9')
        self.leg(row,'reply',SpeechResult='请保密')
        self.reset()
        self.assertNotIn('蓝风车',str(self.one()))
        self.assertTrue(self.one()['no_voice'])
        self.assertEqual(self.one()['choice'],'stop')

    def test_prior_sms_context_and_shipping_negatives(self):
        old=self.draft()
        self.sms('你们发太多短信了，别再发了，拉黑了。')
        self.reset()
        row=self.b.snapshot()['rows'][0]
        self.assertTrue(row['no_sms'])
        self.assertFalse(row['no_voice'] or row['no_contact'])
        self.assertRaises(Problem,self.send,old)
        self.assertRaises(Problem,self.draft)
        self.assertEqual(self.fake.sent,[])
        for line in ('订单还没确认先别发了', '你们发太多短信了，先别发货了',
                     '短信收到，订单没确认先别发了', '短信提醒我了，快递还没确认，别再发了'):
            with self.subTest(line=line):
                self.assertFalse(speech.preference(line))

    def test_combined_message_and_call_withdrawal(self):
        sms,voice=self.draft(),self.draft('voice')
        self.sms('以后别给我发任何消息或打电话，我要退订。')
        self.sms('一般咨询')
        self.reset()
        self.sms('START',MessageSid='SM'+'9'*32)
        for row in sms,voice:
            self.assertRaises(Problem,self.send,row)
            self.assertRaises(Problem,self.draft,row['channel'])
        self.assertTrue(self.b.snapshot()['rows'][0]['no_contact'])
        self.assertEqual(self.fake.sent,[])

    def test_negation_only_applies_to_its_own_clause(self):
        for line in ('我不想退订，但别再给我打电话。','请不要退订短信，别再给我打电话。',
                     '别再打电话了，我不是要退订短信','Do not stop texting me, stop calling me',
                     'No quiero darme de baja, no me llamen','唔係想退訂，唔好再打嚟。'):
            with self.subTest(line=line):
                self.assertEqual(speech.preference(line),'voice')
        self.assertEqual(speech.preference('请停止联系我，不要退订我的预约。'),'all')
        self.assertEqual(speech.preference('以后别给我发任何消息或打电话'),'all')
        self.assertEqual(speech.preference('退订短信，电话照常'),'sms')

    def test_mail_only_launch_has_no_callback_listener(self):
        row=self.draft('voice')
        self.send(row)
        self.c['enable']=['send_mail']
        # The fake listeners never bind, listen or serve. No real config is read.
        with patch.object(start.settings,'get',return_value=self.c), patch.object(start,'Local') as local, \
                redirect_stdout(StringIO()):
            self.assertEqual(start.main(['--live','--home',str(self.home)]),0)
        local.assert_called_once_with(0,None,owner=True)
        self.assertEqual(self.one()['status'],'queued')
        self.assertEqual(len(self.fake.sent),1)

    def test_explicit_channel_scope_in_compound_requests(self):
        examples = [
            ("Please don't call me or text me again.", "all"),
            ("Stop texting or calling me", "all"),
            ("Please unsubscribe me from texts.", "sms"),
            ("Stop sending me sms messages but don't cancel my appointment", "sms"),
            ("Don't stop texting me, but don't call me", "voice"),
            ("No me llames, no borres la cita", "voice"),
            ("No quiero recibir más mensajes ni llamadas", "all"),
            ("¡No más mensajes!", "sms"),
            ("No me envíes más mensajes ni me llames", "all"),
            ("Dejen de enviar mensajes y llamar", "all"),
            ("別再傳簡訊了，我要取消昨天那個預約", "sms"),
            ("唔好再打嚟，唔好再發短訊", "all"),
            ("请不要再给我发短信或打电话。", "all"),
            ("短信太多，麻烦别再发了", "sms"),
            ("别打电话和发短信了", "all"),
            ("以后别给我打电话发短信了", "all"),
            ("我没让你退订，请保留预约", ""),
            ("我想取消预约，不是退订短信", ""),
            ("不用再打电话确认了", "voice"),
            ("我并没有说不要打电话，但不想再收到短信", "sms"),
            ("请别把验证码发给其他人", ""),
            ("请停止给我发送任何消息", "sms"),
            ("不想再收到任何电话或短信", "all"),
            ("麻烦别再发推广短信给我。", "sms"),
            ("别发短信了，打电话跟我确认", "sms"),
            ("Don't call me, please text instead", "voice"),
            ("No me llames, mándame un mensaje", "voice"),
            ("请确认预约，短信没收到。", ""),
            ("我没说不要打电话，但请别再发信息", "sms"),
        ]
        for body, expected in examples:
            with self.subTest(body=body):
                self.assertEqual(speech.preference(body),expected)
