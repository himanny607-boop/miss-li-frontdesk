"""SETUP says to try one channel first. Adding the next one must keep the store's records and opt-outs."""
from copy import deepcopy
from desk.engine import Desk
from desk.settings import Problem
from support import Case,CUSTOMER

class Staged(Case):
    def only(self,*blank):
        c=deepcopy(self.c)
        if 'phone' in blank:
            c['twilio'].update(account_sid='',number='',auth_token='')
        if 'mail' in blank:
            c['smtp']['sender']=''
        return c

    def grow(self,first):
        self.home=self.home/first
        self.home.mkdir(mode=0o700)
        d=Desk(self.home,self.only(first),live=True,twilio=self.fake)
        with d.book.tx() as db:
            d.book.set_pref(db,CUSTOMER,'all')
        self.reset()
        with self.b.tx() as db:
            self.assertEqual(self.b.prefs(db,CUSTOMER)['no_contact'],1)
        self.reset()

    def test_add_phone_after_mail(self):
        self.grow('phone')
        self.assertRaises(Problem,Desk,self.home,self.only('phone'),live=True,twilio=self.fake)

    def test_add_mail_after_phone(self):
        self.grow('mail')

    def test_filled_identity_never_changes(self):
        self.home=self.home/'filled'
        self.home.mkdir(mode=0o700)
        Desk(self.home,self.only('mail'),live=True,twilio=self.fake)
        for group,k in (('twilio','account_sid'),('twilio','number'),(None,'name')):
            c=deepcopy(self.c)
            (c[group] if group else c)[k]='other'
            self.assertRaises(Problem,Desk,self.home,c,live=True,twilio=self.fake)
