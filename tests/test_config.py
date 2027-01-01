from unittest.mock import patch
from pathlib import Path
import os
import tempfile
import unittest
from copy import deepcopy
from xml.etree.ElementTree import fromstring

from desk.settings import Problem,directory,get,init,validate,parse,private,ROOT
from desk.speech import xml,word,VOICES
from desk.web import single
from support import config

class Configuration(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        self.c=config()

    def test_blank_is_off(self):
        init(self.home)
        doc=self.home/'config.json'
        private(doc)
        empty=parse(doc.read_bytes())
        self.assertEqual(validate(empty)['enable'],[])
        self.assertFalse(empty['model']['share_text'])
        self.assertFalse(empty['billing_acknowledged'])
        self.assertEqual(empty['daily_attempts'],0)
        self.assertRaises(Problem,init,self.home)
        self.assertRaises(Problem,get,self.home,True)
        self.assertEqual(doc.read_bytes(),(ROOT/'example.json').read_bytes())

    def test_demo_never_reads_live(self):
        (self.home/'config.json').write_bytes(b'not a config')
        self.assertEqual(get(self.home,False)['twilio']['number'],'')

    def test_permissions(self):
        self.assertRaises(Problem,directory,ROOT/'data')
        with patch('desk.settings.ROOT',self.home/'source'):
            p=directory(self.home/'shop')
        self.assertTrue(p.is_dir())
        if os.name=='posix':
            p.chmod(0o755)
            with patch('desk.settings.ROOT',self.home/'source'):
                self.assertRaises(Problem,directory,p)
            p.chmod(0o700)
            q=self.home/'alias'
            q.symlink_to(p)
            self.assertRaises(Problem,directory,q)
            init(p)
            f=p/'config.json'
            f.chmod(0o644)
            self.assertRaises(Problem,private,f)

    def test_live_lock(self):
        with single(self.home,True), single(self.home,False):
            with self.assertRaises(Problem):
                with single(self.home,True): self.fail()
        with single(self.home,True): pass

    def test_duplicate_config(self):
        self.assertRaises(Problem,parse,b'{"enable":[],"enable":["send_mail"]}')
        self.assertRaises(Problem,parse,b'{"model":{"url":"a","url":"b"}}')
        self.assertRaises(Problem,validate,dict(self.c,unknown=True))

    def test_fees_and_caps(self):
        for n in [None,0,-1,101,1.0,'1',True]:
            self.assertRaises(Problem,validate,dict(self.c,daily_attempts=n))
        for val in [None,'yes',1,False]:
            self.assertRaises(Problem,validate,dict(self.c,billing_acknowledged=val))
        self.assertTrue(validate(dict(self.c,daily_attempts=0,enable=['receive_sms'])))
        for v in [['send_sms','send_sms'],['whatsapp'],['send'],[True]]:
            self.assertRaises(Problem,validate,dict(self.c,enable=v))

    def test_origin_rules(self):
        for v in ['http://shop.example.invalid','https://x.invalid/','https://x.invalid:443',
                  'https://y@x.invalid','https://x.invalid/?q=1','https://X.invalid','']:
            self.assertRaises(Problem,validate,dict(self.c,public_origin=v))
        self.assertTrue(validate(dict(self.c,public_origin='',enable=['send_mail'])))

    def test_credentials(self):
        for section,k,bad in [('twilio','number',''),('twilio','account_sid','ACbad'),
                              ('twilio','auth_token',''),('smtp','port',False),('smtp','user',''),
                              ('smtp','password',''),('smtp','sender','a@b.de\nBcc: x@y.de')]:
            c=deepcopy(self.c)
            c[section][k]=bad
            self.assertRaises(Problem,validate,c)

    def test_compatible_model(self):
        m=self.c['model']
        m.update(share_text=True,name='local-small')
        for base in ['https://vendor.example.invalid','http://127.0.0.1:11434','http://[::1]:8812']:
            m['url']=base+'/v1/chat/completions'
            self.assertTrue(validate(self.c))
        for v in ['http://insecure.example.invalid/v1/chat/completions',
                  'https://user:pw@host.invalid/v1/chat/completions',
                  'https://host.invalid/v1/chat/completions?token=x',
                  'http://127.0.0.1:0/v1/chat/completions','file:///v1/chat/completions','']:
            m['url']=v
            self.assertRaises(Problem,validate,self.c)

    def test_localized_prompts(self):
        for loc,(lang,voice_language,voice) in VOICES.items():
            c=validate(dict(self.c,locale=loc,name='<Test> & Co'))
            x=fromstring(xml(c,word(c,0),'https://voice.example.invalid/next'))
            self.assertIn('<Test> & Co',x.findtext('.//Say'))
            self.assertEqual(x.find('Gather').get('language'),lang)
            self.assertEqual(x.find('.//Say').get('voice'),voice)
            self.assertEqual(x.find('.//Say').get('language'),voice_language)
            self.assertNotIn('Test',[n.tag for n in x.iter()])
            self.assertTrue(all(word(c,n) for n in range(8)))


class VoiceSelection(unittest.TestCase):
    def test_default_unchanged(self):
        from desk.speech import voice_for
        for locale,standard in VOICES.items():
            self.assertEqual(voice_for(validate(dict(config(),locale=locale))),standard)

    def test_no_cross_language_or_unknown_voice(self):
        for value in ['Polly.Emma',None,{'lang':'en-US'},'Polly.Zhiyu/other','',5]:
            with self.assertRaises(Problem):validate(dict(config(),locale='zh-CN',voice=value))

    def test_fifteen_regional_choices(self):
        from desk.speech import pickup,message,REGIONAL_VOICES
        self.assertEqual(set(REGIONAL_VOICES),set(VOICES))
        self.assertEqual(sum(len(x) for x in REGIONAL_VOICES.values()),15)
        job='a'*32
        for locale,voices in REGIONAL_VOICES.items():
            self.assertEqual(len(set(voices)),3)
            stt,spoken,standard=VOICES[locale]
            self.assertEqual(voices[0],standard)
            for voice in voices:
                cfg=validate(dict(config(),locale=locale,voice=voice))
                for doc in (xml(cfg,word(cfg,0),'https://voice.example.invalid/ask'),
                            pickup(cfg,job),message(cfg,job,'test')):
                    tree=fromstring(doc)
                    say=tree.findall('.//Say')
                    self.assertTrue(say)
                    self.assertTrue(all(i.get('language')==spoken and i.get('voice')==voice for i in say))
                    for gather in tree.findall('Gather'):
                        if gather.get('input')=='speech':self.assertEqual(gather.get('language'),stt)
