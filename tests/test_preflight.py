"""Offline live-mode checks use only temporary fixtures, without a transport or sockets."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import socket
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import tempfile
import unittest
from unittest.mock import patch
from desk import book, settings
from desk.engine import Desk
from support import config, Fake, OWNER, CUSTOMER, SID, TOKEN
import start

def limited(kind):
    c=config()
    c['enable']=['send_mail'] if kind=='mail' else ['receive_sms']
    if kind=='mail':
        c['twilio'].update(number='',account_sid='',auth_token='')
        c['public_origin']=''
    else:
        c['smtp'].update(sender='',user='',password='',host='')
    return settings.validate(c)

class Guard(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="shop # % ")))
        self.path=self.home/'desk.sqlite3'
        self.fake=Fake()
        self.bind=self.enterContext(patch.object(socket.socket,'bind',side_effect=AssertionError("no server")))
        self.send=self.enterContext(patch.object(socket.socket,'connect',side_effect=AssertionError("offline")))
        self.save=os.umask(0o077)
        self.addCleanup(os.umask,self.save)
    def tearDown(self):
        self.assertFalse(self.fake.sent)
        self.bind.assert_not_called()
        self.send.assert_not_called()
    def write(self,c):
        p=self.home/'config.json'
        p.write_text(json.dumps(c),encoding="utf-8")
        p.chmod(0o600)
    def open(self,c):
        return Desk(self.home,settings.validate(c),live=True,twilio=self.fake)
    def check(self,c,*args):
        self.write(c)
        out=StringIO()
        with redirect_stdout(out):
            rc=start.main(["--home",str(self.home),"--check",*args])
        for secret in (SID, OWNER, CUSTOMER, TOKEN, 'example.invalid',str(self.home)):
            self.assertNotIn(secret,out.getvalue())
        self.assertEqual(rc,0)
        return out.getvalue()
    def test_read_only_check_does_not_start_or_add_store(self):
        msg=self.check(limited("mail"))
        self.assertIn("新目录",msg)
        self.assertIn("只发邮件",msg)
        self.assertIn("尚未实测",msg)
        self.assertEqual(["config.json"],[p.name for p in self.home.iterdir()])
    def test_foreign_scope_fails_at_check_and_open(self):
        self.open(config())
        contents=self.path.read_bytes()
        for field,value in (("name","Another shop"),("account_sid","AC"+"c"*32),("number",CUSTOMER),("sender","other@example.invalid")):
            c=config()
            dst=c if field=='name' else c['smtp'] if field=='sender' else c['twilio']
            dst[field]=value
            for fn in (self.check,self.open):
                with self.assertRaises(settings.Problem) as e:fn(c)
                self.assertNotIn(value,str(e.exception))
                self.assertNotIn(SID,str(e.exception))
                self.assertEqual(self.path.read_bytes(),contents)
    def test_uncommitted_submission_untouched_and_new_channel_not_bound_by_check(self):
        old=limited('phone')
        old["enable"].append("send_sms")
        app=self.open(old)
        r=app.book
        # Simulate interruption during an approved SMS, then a customer opt-out.
        r.draft(dict(id=book.fresh(),channel='sms',address=CUSTOMER,body="仅用于演练"))
        with r.tx() as db:
            db.execute("UPDATE journal SET status='submitting', approved=1, attempted=1")
            r.set_pref(db,CUSTOMER,'all')
        self.assertEqual(r.snapshot()['rows'][0]['status'],'submitting')
        before=self.path.read_bytes()
        self.assertIn("补接新通道",self.check(config()))
        self.assertEqual(before,self.path.read_bytes())
        reopened=self.open(old)
        self.assertEqual(reopened.book.snapshot()['rows'][0]['status'],'unknown')
        new=self.open(config())
        self.assertEqual(new.book.snapshot()['rows'][0]['status'],'unknown')
        with new.book.tx() as db:
            self.assertEqual(new.book.prefs(db,CUSTOMER)['no_contact'],1)
        self.assertIn("一致",self.check(config()))
        with self.assertRaises(settings.Problem):self.check(old)
    def test_legacy_store_with_prepopulated_inactive_identity(self):
        c=config()
        app=self.open(c)
        c['enable']=['send_mail']
        self.assertIn("一致",self.check(c))
        self.open(c)
        c["twilio"]["number"]=CUSTOMER
        with self.assertRaises(settings.Problem):self.open(c)
        self.open(config())
    def test_typo_in_unused_field_does_not_bind_a_new_store(self):
        c=limited('mail')
        c["twilio"].update(account_sid="not configured yet",number='unknown')
        self.open(c)
        phone=config()
        self.assertIn('补接新通道',self.check(phone))
        self.open(phone)
        self.assertIn('一致',self.check(phone))
    def test_old_email_only_can_add_phone_then_pause_without_resetting_identity(self):
        first=limited("mail")
        self.open(first)
        both=config()
        self.assertIn('补接新通道',self.check(both))
        self.open(both)
        paused=deepcopy(both)
        paused['enable']=['send_mail']
        self.open(paused)
        with self.assertRaises(settings.Problem):self.open(first)
        self.open(both)
    def test_empty_or_damaged_scope_is_not_reassigned(self):
        app=self.open(config())
        with app.book.tx() as db:
            db.execute("DELETE FROM installation WHERE key='scope'")
        before=self.path.read_bytes()
        for fn in (self.check,self.open):
            with self.assertRaises(settings.Problem):fn(config())
            self.assertEqual(self.path.read_bytes(),before)
    def test_bad_database_check_never_repairs_in_place(self):
        self.path.write_bytes(b"invalid")
        self.path.chmod(0o600)
        with self.assertRaises(settings.Problem):self.check(config())
        self.assertEqual(b"invalid",self.path.read_bytes())
    def test_active_journal_halts_onboarding(self):
        self.open(config())
        f=self.home/'desk.sqlite3-journal'
        f.write_bytes(b"unfinished")
        f.chmod(0o600)
        before=self.path.read_bytes()
        with self.assertRaises(settings.Problem):self.check(config())
        self.assertEqual(f.read_bytes(),b"unfinished")
        self.assertEqual(before,self.path.read_bytes())
    def test_same_port_is_rejected_when_using_hooks(self):
        with self.assertRaises(settings.Problem):self.check(config(),"--port","8041","--hooks","8041")
        self.assertIn("只发邮件",self.check(limited("mail"),"--port","8041","--hooks","8041"))
    def test_unavailable_hook_does_not_commit_a_new_channel(self):
        old=limited("mail");self.open(old)
        before=self.path.read_bytes()
        self.write(config())
        with patch.object(start,'Local',side_effect=OSError("not available")),self.assertRaisesRegex(settings.Problem,'--hooks'):
            start.main(["--home",str(self.home),"--live"])
        self.assertEqual(before,self.path.read_bytes())
        self.assertIn("一致",self.check(old))
    def test_mail_port_error_leaves_the_formal_book_absent(self):
        self.write(limited("mail"))
        with patch.object(start,'Local',side_effect=OSError("not available")),self.assertRaisesRegex(settings.Problem,'--port'):
            start.main(["--home",str(self.home),"--live"])
        self.assertFalse(self.path.exists())
    def test_two_shops_cannot_claim_the_same_blank_fields(self):
        self.open(limited("mail"))
        choices=[config(),config()]
        choices[1]['twilio']['number']=CUSTOMER
        ready=Barrier(2,timeout=5)
        def claim(c):
            ready.wait()
            try:
                self.open(c)
                return True
            except settings.Problem:
                return False
        with ThreadPoolExecutor(max_workers=2) as workers:
            result=list(workers.map(claim,choices))
        self.assertEqual(sum(result),1)
        for c,won in zip(choices,result):
            if won:
                self.assertIn('一致',self.check(c))
            else:
                with self.assertRaises(settings.Problem):self.open(c)
                with self.assertRaises(settings.Problem):self.check(c)
    def test_send_only_warning_is_separate_from_confirmed_delivery(self):
        c=config()
        c["enable"]=["send_sms"]
        self.assertIn('看不到客户回复的退订',self.check(c))
        c["enable"].append("receive_sms")
        self.assertNotIn('看不到客户回复的退订',self.check(c))

    def test_truncated_config_preserves_formal_store(self):
        self.open(config())
        self.write(config())
        before=self.path.read_bytes()
        file=self.home/"config.json"
        file.write_bytes(file.read_bytes()[:105])
        for mode in ("--live","--check"):
            with self.assertRaises(settings.Problem):
                start.main(["--home",str(self.home),mode])
            self.assertEqual(before,self.path.read_bytes())
        self.assertIn("一致",self.check(config()))
