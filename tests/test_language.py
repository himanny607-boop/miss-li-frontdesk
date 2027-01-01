import unittest
from pathlib import Path
import json
from desk.speech import preference
from desk.transport import transition

def rows(name):
    return json.loads(Path(__file__).with_name(name+'.json').read_text(encoding='utf-8'))

def check(data):
    ch,state,steps,final=data
    for item in steps:
        state=transition(ch,state,item)
    return state,final

class Examples(unittest.TestCase):
    pass

def test_rule(row):
    def run(self):
        self.assertEqual(preference(row[1]) or 'none',row[2])
    return run

def test_receipt(row):
    def run(self):
        self.assertEqual(*check(row))
    return run

for i,row in enumerate(rows('words')):
    setattr(Examples,'test_%02d_%s_%s'%(i,row[0],row[2]),test_rule(row))
for i,row in enumerate(rows('receipts')):
    setattr(Examples,'test_transition_%02d'%i,test_receipt(row))

extra = [
    ("不是说别联系我，我想知道几点开门", "none"),
    ("她说别再给我发短信了", "none"),
    ("What if I unsubscribe now?", "none"),
    ("Please don't stop sending me texts", "none"),
    ("If I stop will I lose my time? Stop texting me.", "sms"),
    ("My reschedule was canceled, when can I book?", "none"),
    ("Stop calling me", "voice"),
    ("I need to stop by this evening", "none"),
    ("请不要再给我发短信", "sms"),
    ("唔好再聯絡我", "all"),
    ("唔好再打電話俾我", "voice"),
    ("不要再给我打电话", "voice"),
    ("请发短信，不要打电话", "voice"),
    ("¿Qué pasa si no me manden mensajes?", "none"),
    ("取消了不用给我打电话了", "voice"),
    ("If I stop texting now, will my appointment remain?", "none"),
    ("我只是问费用，别取消预约", "none"),
    ("STOP", "sms"),
    ("START", "resume_sms"),
    ("Don't call me or text me", "all"),
]
for i,(text,expected) in enumerate(extra):
    setattr(Examples,'test_extra_%02d'%i,test_rule(['x',text,expected]))

from desk.speech import topic,classify

def test_route(row):
    def run(self):
        x=topic(row[1])
        self.assertEqual(classify(row[1]) if x=='note' else x,row[2],row[1])
    return run

for i,row in enumerate(rows('voicefaq')):
    setattr(Examples,'test_faq_%02d'%i,test_route(row))
for i,row in enumerate(rows('contact')):
    setattr(Examples,'test_prefs_%02d'%i,test_rule(row))
