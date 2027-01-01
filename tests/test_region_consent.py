"""Fictional, signed forms through the three text intake routes. No external services."""
import json
from pathlib import Path
from unittest.mock import Mock
from desk.settings import Problem
from support import Case, CUSTOMER, OWNER


SAMPLES = json.loads(Path(__file__).with_name('region_consent.json').read_text(encoding='utf-8'))
EXTRA = [
    ('zh-CN', '今天先别给我打电话，明天再说。', 'normal'),
    ('zh-CN', '我撤回短信联系的许可，电话照常。', 'sms'),
    ('zh-CN', '我撤回保存短信的同意，蓝纸扇。', 'private'),
    ('zh-CN', '请别转发我的短信，蓝纸扇。', 'private'),
    ('zh-CN', '蓝纸扇，别保存短信，也别再给我打电话。', 'voice'),
    ('zh-CN', '我不是说电话短信都不要了，按原来就行。', 'normal'),
    ('yue-HK', '今日唔好打電話俾我，聽日再講。', 'normal'),
    ('yue-HK', '我收返電話聯絡嘅授權，短訊照發。', 'voice'),
    ('yue-HK', '我收返錄低電話嘅授權，藍紙扇。', 'private'),
    ('yue-HK', '唔好轉發我嘅短訊，藍紙扇。', 'private'),
    ('yue-HK', '藍紙扇，唔好留底，亦唔使再發短訊。', 'sms'),
    ('yue-HK', '唔係叫你唔使打電話，陣間照打。', 'normal'),
    ('en-GB', "Please don't ring me today. Try tomorrow.", 'normal'),
    ('en-US', 'I revoke permission for calls, keep sending texts.', 'voice'),
    ('en-US', 'I revoke my consent to record calls. Blue fan.', 'private'),
    ('en-GB', 'I withdraw permission to save my text messages. Blue fan.', 'private'),
    ('en-US', 'Do not save my texts, and stop calling me. Blue fan.', 'voice'),
    ('en-GB', "I'm not saying don't ring back, please do.", 'normal'),
    ('es-MX', 'No me llamen hoy, mañana sí.', 'normal'),
    ('es-MX', 'Retiro mi permiso para recibir mensajes, las llamadas siguen.', 'sms'),
    ('es-MX', 'Retiro mi consentimiento para grabar llamadas. Abanico azul.', 'private'),
    ('es-MX', 'Revoco mi permiso para guardar mis mensajes. Abanico azul.', 'private'),
    ('es-MX', 'No guarden mis mensajes, no me marquen. Abanico azul.', 'voice'),
    ('es-MX', 'Si digo que no me marquen, ¿qué pasa?', 'normal'),
    ('zh-CN', '我不同意通话录音。蓝纸扇。', 'private'),
    ('zh-CN', '请别把我的短信转给店主。蓝纸扇。', 'private'),
    ('zh-CN', '别再用电话联系我，发短信就好。', 'voice'),
    ('zh-CN', '别再打电话，也不要发短信。', 'both'),
    ('yue-HK', '我唔同意通話錄音。藍紙扇。', 'private'),
    ('yue-HK', '唔好將我嘅短訊轉發畀老細，藍紙扇。', 'private'),
    ('yue-HK', '唔好再用短訊搵我，打電話就得。', 'sms'),
    ('yue-HK', '唔好再用電話聯絡我，短訊照發。', 'voice'),
    ('en-GB', 'I withdraw consent for call recording. Blue fan.', 'private'),
    ('en-US', 'I do not consent to recording calls. Blue fan.', 'private'),
    ('en-GB', 'Do not contact me by phone. You may still text me.', 'voice'),
    ('en-US', 'Do not contact me by email.', 'normal'),
    ('es-MX', 'Retiro mi consentimiento para la grabación de llamadas. Abanico azul.', 'private'),
    ('es-MX', 'No autorizo la grabación de llamadas. Abanico azul.', 'private'),
    ('es-MX', 'No me contacten por SMS. Pueden llamar.', 'sms'),
    ('es-MX', 'No me contacten por teléfono ni por SMS.', 'both'),
]


class Regional(Case):
    def leg(self, row, route, **values):
        body = dict(CallSid='CA'+row['id'], From=OWNER, To=CUSTOMER, Direction='outbound-api')
        return self.form('/v1/'+route+'/'+row['id'],dict(body,**values))

    def intake(self, route, text):
        if route=='sms':
            self.sms(text)
        elif route=='voice':
            self.call()
            self.call(1,text)
        else:
            job=self.draft('voice')
            self.send(job)
            self.leg(job,'choice',Digits='1')
            self.leg(job,'reply',SpeechResult=text)

    def check_route(self, route, locale, text, expected):
        self.c['locale']=locale
        self.c.pop('voice',None)
        self.c['model'].update(share_text=True,url='https://model.example.invalid/v1/chat',name='demo')
        model=self.d.model=Mock(side_effect=TimeoutError)
        self.intake(route,text)
        self.reset()
        row=self.one()
        kind=row['reply_kind' if route=='reply' else 'category']
        self.assertEqual((row['no_voice'],row['no_sms'],row['no_contact']),
                         (expected=='voice',expected=='sms',expected=='both'))
        if expected in ('normal','ambiguous'):
            self.assertNotIn(kind,('preference','protected'))
        else:
            self.assertEqual(kind,'protected' if expected=='private' else 'preference')
            self.assertNotIn(text,str(row))
            model.assert_not_called()
        for ch in ('sms','voice'):
            if expected in (ch,'both'):
                self.assertRaises(Problem,self.draft,ch)
            else:
                self.draft(ch)  # creating a draft confers no permission to send
        self.assertEqual(len(self.fake.sent),int(route=='reply'))

    def test_old_draft_and_new_draft_differ_from_private_reply(self):
        old=self.draft('sms')
        self.call()
        self.call(1,'唔使再發短訊，唔好留底，藍紙扇。')
        self.reset()
        self.assertRaises(Problem,self.send,old)
        self.assertRaises(Problem,self.draft,'sms')
        self.draft('voice')
        self.draft('email')  # no link between a phone number and a separate email address
        self.assertNotIn('藍紙扇',str(self.b.snapshot()))
        self.assertEqual(self.fake.sent,[])

    def test_no_pickup_does_not_grant_or_revoke_contact(self):
        job=self.draft('voice')
        self.send(job)
        self.receipt(job,'no-answer')
        row=self.one()
        self.assertFalse(row['no_voice'] or row['no_sms'] or row['no_contact'])
        self.assertRaises(Problem,self.send,self.draft('voice'),consent=False)
        self.assertEqual(len(self.fake.sent),1)

    def test_privacy_and_opt_out_remove_prior_turn(self):
        self.call()
        self.call(1,'Blue fan. I want an appointment.')
        self.call(2,'I withdraw permission to record calls, and stop sending texts.')
        self.reset()
        row=self.one()
        self.assertTrue(row['no_sms'])
        self.assertFalse(row['no_contact'] or row['no_voice'])
        self.assertNotIn('Blue fan',str(row))


def make_check(route,case):
    def run(self):
        self.check_route(route,*case)
    return run


for i,case in enumerate(SAMPLES+EXTRA,1):
    for route in ('sms','voice','reply'):
        setattr(Regional, 'test_case_%02d_%s'%(i,route),make_check(route,case))
