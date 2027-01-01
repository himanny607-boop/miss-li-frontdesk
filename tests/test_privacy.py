"""Consent and privacy must survive retries and a slow optional classifier."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch
from xml.etree.ElementTree import fromstring

from desk.engine import HANG, EMPTY
from desk.settings import Problem
from desk import speech
from support import Case, CALL, SMS, CUSTOMER, OWNER

class PrivateIntake(Case):
    def enable(self):
        self.c['model'].update(share_text=True,url='https://model.example.invalid/v1/chat/completions',name='desk')
        self.d.model=Mock(side_effect=TimeoutError)

    def test_explicit_hold_never_goes_to_model(self):
        self.enable()
        self.call()
        reply=self.call(1,"请保密，蓝色纸鹤，别记下来")
        self.assertIn('没有保存',reply)
        self.d.model.assert_not_called()
        self.assertNotIn("纸鹤",str(self.one()))
        self.assertEqual(self.one()['category'],'protected')

    def test_earlier_part_of_held_call_hidden(self):
        self.call()
        self.call(1,'今天几点开门，琥珀色')
        self.call(2,'刚才说的请不要存，保密')
        self.assertNotIn('琥珀色',str(self.one()))
        self.assertEqual(self.one()['category'],'protected')

    def test_no_other_contact_erased(self):
        self.sms("蓝色纸鹤")
        self.sms("请保密，不要记下紫色果冻",MessageSid='SM'+'7'*32,From='+12025550143')
        view=self.b.snapshot()
        self.assertIn('纸鹤',str(view))
        self.assertNotIn('果冻',str(view))
        self.assertEqual(len(view["rows"]),2)

    def test_model_must_not_block_incoming_stop(self):
        self.enable()
        self.call()
        entered,leave,done=Event(),Event(),Event()
        def slow(*args):
            entered.set()
            leave.wait(5)
            return 'note'
        def stop():
            self.sms('STOP')
            done.set()
        with patch.object(speech,'ask_model',side_effect=slow) as infer, ThreadPoolExecutor(4) as workers:
            waiting=workers.submit(self.call,1,'一般咨询')
            try:
                self.assertTrue(entered.wait(2))
                duplicate=workers.submit(self.call,1,'一般咨询')
                cancel=workers.submit(stop)
                self.assertTrue(done.wait(1.5),'STOP waited for inference')
            finally:
                leave.set()
            cancel.result(timeout=2)
            self.assertEqual(waiting.result(timeout=2),duplicate.result(timeout=2))
            self.assertEqual(infer.call_count,1)
        self.assertEqual(self.b.snapshot()['total'],2)
        with self.assertRaises(Problem):
            self.draft('sms')

    def test_wrong_caller_content_never_sent_for_inference(self):
        self.enable()
        self.call()
        with self.assertRaises(Problem):
            self.call(1,'一般咨询',From='+12025550143')
        self.d.model.assert_not_called()

    def test_call_allows_last_correction(self):
        self.call()
        first=self.call(1,'我想预约周二上午')
        self.assertEqual(fromstring(first).find('Gather').get('action').split('/')[-1],'2')
        second=self.call(2,'改到周三下午')
        self.assertIn('店主确认',second)
        self.assertNotIn('Gather',second)
        item=self.one()
        self.assertEqual(item['category'],'appointment')
        self.assertIn('周三',item['body'])
        self.assertIn('最后补充',item['body'])
        self.assertEqual(second,self.call(2,'改到周三下午'))
        self.assertEqual(item,self.one())

    def test_no_correction_keeps_original(self):
        self.call()
        self.call(1,'预约周二')
        item=self.one()
        self.assertEqual(self.call(2,''),HANG)
        self.assertEqual(item,self.one())

    def test_private_last_word_removes_old_appointment(self):
        self.call()
        self.call(1,'想预约周二')
        self.call(2,'保密，刚才的不要保存，别打电话给我')
        item=self.one()
        self.assertTrue(item['no_voice'])
        self.assertFalse(item['no_sms'])
        self.assertNotIn('周二',item['body'])
        self.assertEqual(item['category'],'preference')
        with self.assertRaises(Problem):
            self.draft('voice')

    def test_refusal_takes_priority_on_same_message(self):
        self.sms('我想知道营业时间')
        self.sms('请保密，不要再发短信，蓝鹦鹉',OptOutType='STOP')
        self.assertTrue(self.one()['no_sms'])
        self.assertNotIn('蓝鹦鹉',str(self.one()))
        self.assertEqual(self.one()['category'],'preference')
        record=self.one()
        self.sms('请保密，不要再发短信，蓝鹦鹉',OptOutType='STOP')
        self.assertEqual(record,self.one())
        self.reset()
        self.sms('我想知道营业时间')
        with self.assertRaises(Problem):
            self.draft('sms')

    def test_other_number_cannot_move_consent(self):
        self.sms('一般留言')
        with self.assertRaises(Problem):
            self.sms('STOP',From='+12025550143')
        self.assertFalse(self.one()['no_sms'])

    def test_voice_opt_out_supersedes_earlier_pickup(self):
        d=self.draft('voice',body='本周营业时间略有调整')
        self.send(d)
        path='/v1/choice/'+d['id']
        f=dict(From=OWNER,To=CUSTOMER,Direction='outbound-api',CallSid='CA'+d['id'])
        self.assertIn('营业时间',self.form(path,dict(f,Digits='1')))
        self.assertNotIn('营业时间',self.form(path,dict(f,Digits='9')))
        self.assertTrue(self.one()['no_voice'])
        self.assertEqual(self.form(path,dict(f,Digits='1')),HANG)
        self.assertNotIn('营业时间',self.form(path,dict(f,Digits='9')))
        with self.assertRaises(Problem):self.draft('voice')

    def test_upgraded_voice_refusal_masks_earlier_reply(self):
        d=self.draft('voice')
        self.send(d)
        f=dict(From=OWNER,To=CUSTOMER,Direction='outbound-api',CallSid='CA'+d['id'])
        self.form('/v1/choice/'+d['id'],dict(f,Digits='1'))
        reply='/v1/reply/'+d['id']
        self.form(reply,dict(f,SpeechResult='紫色风车'))
        self.form(reply,dict(f,SpeechResult='不要再打电话，请保密'))
        self.assertTrue(self.one()['no_voice'])
        self.assertNotIn('风车',str(self.one()))
        self.assertEqual(self.one()['reply_kind'],'preference')
        self.assertEqual(len(self.fake.sent),1)

    def test_multilingual_privacy_requests(self):
        examples=[["zh","刚才那段关于我过敏史的话千万别保存，也别转告你们店主，帮我直接撤回吧。",True],
                  ["zh","这件事我只跟客服说，请务必保密，不要留任何聊天记录或录音。",True],
                  ["zh","我刚才不小心提了家里地址，这段内容请马上删除，千万别传给店里其他人。",True],
                  ["zh","这个投诉原因就别记在系统里了，也别告诉老板，我自己处理就行。",True],
                  ["zh","请问你们店周末晚上营业到几点，门口方便临时停车吗？",False],
                  ["en","Please do not save what I just mentioned about my medical condition, and do not pass it on to the shop owner.",True],
                  ["en","Keep this completely off the record and delete my previous remark from your logs, please.",True],
                  ["en","I want to retract what I just said about my personal budget, so please do not share it with the manager.",True],
                  ["en","Can you make sure this part of our call stays strictly confidential and is not stored anywhere?",True],
                  ["en","Hi, could you tell me if your store offers gift wrapping and what your holiday hours are?",False],
                  ["zh-HK","頭先我講嗰啲私人嘢千祈唔好留底，亦都唔好同老細講，幫我撤回佢啦。",True],
                  ["zh-HK","呢件事淨係同你講，記得保密，唔好錄音同埋唔好記低喺系統度。",True],
                  ["zh-HK","唔該幫我刪走頭先嗰句關於我屋企嘅嘢，唔好轉達畀店主聽呀。",True],
                  ["zh-HK","我唔想呢段對話有任何紀錄，麻煩你唔好保存，當我冇講過。",True],
                  ["zh-HK","唔該我想問下你哋間舖今日開到幾點，同埋有冇素食餐單？",False],
                  ["es-MX","Por favor no guardes lo que acabo de decir sobre mi situación personal y no se lo comentes al dueño.",True],
                  ["es-MX","Te pido que esto quede en total confidencialidad, no lo anotes ni lo grabes en el sistema.",True],
                  ["es-MX","Quiero retirar lo que mencioné hace un momento sobre mi familia, bórralo y no lo pases a la tienda.",True],
                  ["es-MX","Asegúrate de que esta parte no se archive ni se le reenvíe al encargado del local, por favor.",True],
                  ["es-MX","Hola, ¿me podrías decir a qué hora abren mañana y si aceptan pago con tarjeta?",False]]
        for lang,words,expected in examples:
            with self.subTest(locale=lang,words=words):
                self.assertEqual(speech.private_request(words),expected)

    def test_local_appointment_demo_is_one_item(self):
        from desk.engine import Desk
        test = Desk(self.home,self.c,live=False)
        request=dict(kind='voice',text='先约周二',correction='改到周三',id='a'*32)
        result=test.owner('practice',request)
        self.assertIn('店主确认',result['answer'])
        self.assertEqual(test.owner('practice',request),result)
        rows=test.book.snapshot()['rows']
        self.assertEqual(len(rows),1)
        self.assertIn("周三",rows[0]['body'])
        self.assertEqual(self.b.snapshot()['total'],0)
        self.assertEqual(self.fake.sent,[])
        with self.assertRaises(Problem):self.d.owner('practice',request)

    def test_last_appointment_turn_five_locales(self):
        samples={'zh-CN':('想预约周二','改到周三'),'yue-HK':('想預約星期二','改到星期三'),
            'en-US':('Book Tuesday','Make it Wednesday'),'en-GB':('Appointment on Tuesday','Wednesday please'),
            'es-MX':('Quiero una cita el martes','Mejor el miércoles')}
        for n,(locale,(first,last)) in enumerate(samples.items()):
            self.c['locale']=locale
            call='CA'+format(121+n,'032x')
            self.call(CallSid=call)
            def say(turn,text):
                return self.form('/v1/hear/'+call+'/'+str(turn),dict(CallSid=call,From=CUSTOMER,
                    To=OWNER,Direction='inbound',SpeechResult=text))
            prompt=fromstring(say(1,first)).find('Gather')
            self.assertIsNotNone(prompt)
            self.assertIn(speech.correction(self.c),prompt.findtext('Say'))
            self.assertEqual(prompt.get('language'),speech.VOICES[locale][0])
            result=fromstring(say(2,last))
            self.assertIsNone(result.find('Gather'))
            self.assertIn(speech.word(self.c,3),result.findtext('Say'))
            self.assertIn(last,self.b.snapshot()['rows'][0]['body'])
        self.assertEqual(self.b.snapshot()['total'],5)

    def test_unclear_privacy_still_withheld(self):
        self.enable()
        self.call()
        answer=self.call(1,'请别记录这段，画眉',Confidence='0.2')
        self.assertIn('没有保存',answer)
        self.assertNotIn('画眉',str(self.one()))
        self.d.model.assert_not_called()

    def test_anonymous_refusal_does_not_claim_identification(self):
        self.call(From='anonymous')
        xml=self.call(1,"不要再打电话",From='anonymous')
        self.assertIn('没显示号码',xml)
        self.assertNotIn('已记下您的联系偏好',xml)
        self.assertEqual(xml,self.call(1,"不要再打电话",From='anonymous'))
        self.assertFalse(self.one()['address'])
        self.assertFalse(self.b.snapshot(address=CUSTOMER)['rows'])

    def test_wrong_route_never_reaches_optional_model(self):
        self.enable()
        self.call()
        for turn in (2,3):
            with self.assertRaises(Problem):self.call(turn,'有事需要咨询')
        self.d.model.assert_not_called()
        self.assertEqual(self.one()['status'],'started')

    def test_private_terminals_never_reopen_automatic_prompts(self):
        self.call()
        self.call(1,'营业时间')
        held=self.call(1,'请保密，朱鹮')
        self.assertNotIn('Gather',held)
        self.assertNotIn('朱鹮',str(self.one()))
        self.assertEqual(self.one()['category'],'protected')
        self.assertNotIn('Gather',self.call(1,'营业时间'))
        self.assertEqual(self.call(2,'还在吗'),HANG)
        self.assertNotIn('还在吗',str(self.one()))
