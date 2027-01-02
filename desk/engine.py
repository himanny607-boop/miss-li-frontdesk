"""Twilio form webhooks, bounded speech turns and a separate, local owner interface."""
import base64
import hashlib
import hmac
import re
import threading
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl

from . import speech, transport
from .book import Book,allowed,clean,address_ok
from .line import Client,_number,_is_sid
from .settings import need,Problem

EMPTY='<Response />'
HANG='<Response><Hangup /></Response>'
def signed(token,url,form):
    # Reuse the server's Twilio URL + sorted form signature, with the configured public origin.
    base=url+''.join(name+value for name,value in sorted(form.items()))
    digest=hmac.new(token.encode('ascii'),base.encode('utf-8'),hashlib.sha1).digest()
    return base64.b64encode(digest).decode('ascii')

def verify(c,path,body,header):
    need(re.fullmatch(r'/v1/(?:voice|sms|hear/CA[0-9a-fA-F]{32}/[1-3]|(?:receipt|choice|reply)/[a-f0-9]{32})',path),
         "请求路径不符")
    try:
        items=parse_qsl(body.decode('utf-8'),keep_blank_values=True,strict_parsing=True,
                        errors='strict',max_num_fields=128)
    except (ValueError,UnicodeError) as exc:
        raise Problem("请求格式不符") from exc
    form=dict(items)
    need(len(items)==len(form) and all(re.fullmatch('[a-zA-Z0-9_.-]{1,80}',k) for k in form),"字段不符")
    t=c['twilio']
    need(t['auth_token'] and form.get('AccountSid')==t['account_sid'] and
         isinstance(header,str) and header.isascii() and
         hmac.compare_digest(signed(t['auth_token'],c['public_origin']+path,form),header),"签名或账户不符")
    return form

def voice_form(body):
    if not body:
        return ''
    if not body.isprintable() or len(body)>2000:
        # Even a malformed transcript can withdraw permission. The intake
        # paths replace such text with a fixed notice and never classify it.
        if speech.preference(body,channel='voice') or speech.private_request(body):
            return body
        return ''
    return body.strip()

def safe_confidence(raw):
    if raw is None or raw=='':
        return True
    try:
        return 0.58<=float(raw)<=1
    except (TypeError,ValueError):
        return False

class Desk:
    def __init__(self,home,config,*,live=False,clock=None,twilio=None,mail=None,model_client=None):
        self.live=live
        self.c=config
        self.book=Book(home,config,live,**({'clock':clock} if clock else {}))
        self.twilio=twilio
        self.mail=mail
        self.model=model_client
        self._turns=threading.Condition()
        self._pending=set()
        if live and twilio is None and set(config['enable']) & {'send_sms','place_calls'}:
            self.twilio=Client(config)

    def webhook(self,path,body,signature):
        need(self.live,"练习环境不接收外部请求")
        form=verify(self.c,path,body,signature)
        if path.startswith('/v1/receipt/'):
            self.receipt(path.split('/')[-1],form)
            return ''
        if path.startswith(('/v1/choice/','/v1/reply/')):
            return self.outbound(path,form)
        need(form.get('To')==self.c['twilio']['number'],"非本店号码")
        return self.receive(path,form)

    def receipt(self,k,f):
        sms='MessageSid' in f
        need(sms!=('CallSid' in f),"回执标识不符")
        kind='sms' if sms else 'voice'
        provider=f['MessageSid' if sms else 'CallSid']
        item=f.get('MessageStatus' if sms else 'CallStatus')
        # Pausing new submissions must not discard a signed result for an existing attempt.
        need(_is_sid('sms' if sms else 'call',provider) and isinstance(item,str) and
             f.get('From')==self.c['twilio']['number'] and address_ok(f.get('To'),kind),"回执归属不符")
        states=({'accepted','queued','sending','sent','delivered','undelivered','failed','canceled'} if sms
                else {'queued','initiated','ringing','in-progress','answered','completed','busy','failed','no-answer','canceled'})
        need(item in states,"回执状态无法核实")
        self.book.result(k,provider,item,receipt=True,address=f['To'],kind=kind)

    def outbound(self,path,f):
        """Disclose only an approved, non-private message on a correlated outbound leg.
        A DTMF choice proves neither identity nor human pick-up. Never infer completion.
        """
        job=path.rsplit('/',1)[1]
        sid=f.get('CallSid')
        enabled=allowed(self.c,'place_calls')
        need(_is_sid('call',sid) and 'MessageSid' not in f
             and f.get('From')==self.c['twilio']['number'] and f.get('Direction')=='outbound-api',
             "非本店外拨")
        now=self.book.now()
        with self.book.tx() as db:
            row=db.execute("""SELECT * FROM journal WHERE id=? AND direction='out'
                          AND channel='voice' AND attempted IS NOT NULL AND consent=1""",(job,)).fetchone()
            need(row and row['address']==f.get('To') and row['provider'] in (None,sid),"外拨不匹配")
            # DTMF or a spoken reply can arrive before the API creation response.
            need(not db.execute("SELECT 1 FROM journal WHERE provider=? AND id<>?",(sid,job)).fetchone())
            opt=self.book.prefs(db,row['address'])
            prev=db.execute('SELECT * FROM conversations WHERE job=?',(job,)).fetchone()
            if path.startswith('/v1/choice/'):
                digit=f.get('Digits','')
                if not enabled and digit!='9':
                    return HANG
                if digit in ('1','9') and row['status'] in ('busy','no-answer'):
                    db.execute("""UPDATE journal SET status='review',closed=0,next_at=0,
                                modified=?,revision=revision+1 WHERE id=?""",(now,job))
                permitted=(self.book.permitted(opt,'voice') and row['prefs']==opt['revision'] and
                           not (self.live and speech.protected(row['body'])) and
                           not row['closed'] and 0<=now-row['attempted']<900 and
                           row['status'] not in ('completed','busy','failed','no-answer','canceled','review'))
                if prev and digit=='9' and prev['choice']!='stop':
                    self.book.set_pref(db,row['address'],'voice')
                    db.execute("UPDATE conversations SET choice='stop' WHERE job=?",(job,))
                    db.execute("""UPDATE journal SET modified=?,revision=revision+1,closed=0,next_at=0
                                WHERE id=?""",(now,job))
                    return speech.xml(self.c,speech.word(self.c,5)) if enabled else HANG
                if prev:
                    if prev['choice']=='listen' and digit=='1' and permitted and not prev['reply_at']:
                        return speech.message(self.c,job,row['body'])
                    if enabled and prev['choice']=='stop' and digit=='9':
                        return speech.xml(self.c,speech.word(self.c,5))
                    return HANG
                if digit=='9':
                    self.book.set_pref(db,row['address'],'voice')
                    choice='stop'
                    answer=speech.xml(self.c,speech.word(self.c,5))
                elif digit=='1' and permitted:
                    choice='listen'
                    answer=speech.message(self.c,job,row['body'])
                else:
                    choice='skip'
                    answer=HANG
                db.execute('INSERT INTO conversations (job,choice) VALUES(?,?)',(job,choice))
            else:
                need(prev and (prev['choice']=='listen' or prev['reply_at']) and row['provider']==sid,"未选择收听")
                text=voice_form(f.get('SpeechResult',''))
                pref=speech.preference(text,channel='voice')
                hold=speech.private_request(text)
                if not enabled and not (pref or hold):
                    return HANG
                if prev['reply_at']:
                    if pref:
                        self.book.set_pref(db,row['address'],pref)
                    if prev['reply_kind']=='preference' or not (pref or hold and prev['reply_kind']!='protected'):
                        return HANG
                if pref:
                    self.book.set_pref(db,row['address'],pref)
                    kind='preference'
                    text='对方更新了联系偏好，请核对'
                    answer=speech.xml(self.c,speech.word(self.c,5))
                elif not text or not safe_confidence(f.get('Confidence')) and not hold:
                    kind='unclear' if text else 'empty'
                    text='回复没听清，请核对' if text else ''
                    answer=HANG
                elif speech.protected(text):
                    kind='protected'
                    text='可能含私密信息，未保存正文'
                    answer=speech.xml(self.c,speech.redacted(self.c))
                else:
                    kind=speech.classify(text)
                    answer=speech.xml(self.c,speech.word(self.c,3 if kind=='appointment' else 4))
                db.execute("""UPDATE conversations SET reply=?,reply_kind=?,reply_at=? WHERE job=?""",
                           (text,kind,now,job))
            db.execute("""UPDATE journal SET provider=?,modified=?,revision=revision+1,closed=0,next_at=0
                        WHERE id=?""",(sid,now,job))
            return answer if enabled else HANG

    def receive(self,path,f):
        is_sms=path=='/v1/sms'
        need(allowed(self.c,'receive_sms' if is_sms else 'receive_calls'),"未开放接收")
        provider=f.get('MessageSid' if is_sms else 'CallSid')
        need(_is_sid('sms' if is_sms else 'call',provider),"编号不合法")
        who=f.get('From','')
        if not address_ok(who,'voice'):
            need(not is_sms and who.casefold() in ('','anonymous','unknown','restricted','unavailable','private'),
                 "不支持该地址")
            who=''
        if is_sms:
            need('CallSid' not in f,"非短信")
        else:
            need('MessageSid' not in f and f.get('Direction','inbound')=='inbound',"非来电")
        key=path+':'+provider
        if is_sms or path=='/v1/voice':
            with self.book.tx() as db:
                hit=self._replay(db,key,provider,who,f,is_sms)
                if hit is not None:
                    return hit
                if is_sms:
                    note=f.get('Body','').strip() or '收到一条无文字消息，附件未下载'
                    self.book.inbound(db,'sms',provider,who,note,opt=f.get('OptOutType',''))
                    answer=EMPTY
                else:
                    self.book.inbound(db,'voice',provider,who,'',state='started')
                    answer=speech.xml(self.c,speech.word(self.c,0),self.action(provider,1))
                return self._save_reply(db,key,answer)
        # One active listener per store. Only retries of this particular
        # call wait for its classifier. SMS and other calls keep moving.
        with self._turns:
            self._turns.wait_for(lambda: provider not in self._pending)
            self._pending.add(provider)
        try:
            return self._hear(path,key,f,provider,who)
        finally:
            with self._turns:
                self._pending.remove(provider)
                self._turns.notify_all()

    def _save_reply(self,db,key,answer):
        db.execute("INSERT INTO replies VALUES(?,?,?)",(key,answer,self.book.now()))
        return answer

    def _replay(self,db,key,provider,who,f,is_sms):
        hit=db.execute('SELECT answer FROM replies WHERE event=?',(key,)).fetchone()
        if not hit:
            return None
        row=db.execute("SELECT * FROM journal WHERE provider=? AND direction='in'",(provider,)).fetchone()
        need(row and row['address']==who,"会话来源不符")
        # Ignore new free text on a repeated ID. A later privacy or STOP
        # flag can only narrow, never expand, permission.
        kind='sms' if is_sms else 'voice'
        text=f.get('Body' if is_sms else 'SpeechResult','')
        pref=speech.preference(text,f.get('OptOutType','') if is_sms else '',kind)
        hold=speech.private_request(text)
        stop=pref in ('all','sms','voice')
        changed=stop and self.book.set_pref(db,who,pref)
        if stop or hold:
            category='preference' if stop or row['category']=='preference' else 'protected'
            if changed or category!=row['category'] or hold and '\n' in row['body']:
                summary='请按最新联系偏好处理' if category=='preference' else '对方要求保密，留言内容已隐藏'
                db.execute("""UPDATE journal SET category=?,body=?,closed=0,next_at=0,modified=?,
                              revision=revision+1 WHERE id=?""",(category,summary,self.book.now(),row['id']))
            if not is_sms:
                answer=speech.xml(self.c,speech.preference_ack(self.c,who) if stop else speech.redacted(self.c))
                # Preserve proof that the next turn was already offered.
                # Its old prompt is suppressed below on ordinary retries.
                if answer!=hit[0] and '<Gather' not in hit[0]:
                    db.execute("UPDATE replies SET answer=? WHERE event=?",(answer,key))
                return answer
        if not is_sms and row['category'] in ('preference','protected') and '<Gather' in hit[0]:
            return HANG
        return hit[0]

    def _hear(self,path,key,f,provider,who):
        c=self.c
        turn=int(path[-1])
        need(path==f'/v1/hear/{provider}/{turn}',"通话标识不符")
        prev=('/v1/voice' if turn==1 else f'/v1/hear/{provider}/{turn-1}')+':'+provider
        with self.book.tx() as db:
            hit=self._replay(db,key,provider,who,f,False)
            if hit is not None:
                return hit
            cached=db.execute('SELECT answer FROM replies WHERE event=?',(prev,)).fetchone()
            prior=db.execute("SELECT * FROM journal WHERE provider=? AND direction='in' AND channel='voice'",(provider,)).fetchone()
            need(prior and prior['address']==who,"通话归属不符")
            heard=voice_form(f.get('SpeechResult',''))
            stop=speech.preference(heard,channel='voice')
            sensitive=speech.protected(heard)
            if cached and prior['category'] in ('protected','preference') and not stop:
                return self._save_reply(db,key,HANG)
            need(cached and self.action(provider,turn) in cached[0],"上一轮已结束或不匹配")
            if not safe_confidence(f.get('Confidence')) and not (stop or speech.private_request(heard)):
                heard=''
            if not heard:
                if turn==1:
                    answer=speech.xml(c,speech.word(c,1),self.action(provider,2))
                elif prior['body']:
                    answer=HANG
                else:
                    self.book.inbound(db,'voice',provider,who,'',category='missed',state='missed')
                    answer=speech.xml(c,speech.word(c,2))
                return self._save_reply(db,key,answer)
        correcting=prior['category']=='appointment'
        topic=speech.topic(heard) if not (stop or sensitive or correcting) else 'note'
        if topic=='note' and not (stop or sensitive or correcting) and self.live and c['model']['share_text']:
            topic=speech.ask_model(c,heard,self.model)
        info=c.get(topic) if topic in ('hours','location') else None
        with self.book.tx() as db:
            self.book.inbound(db,'voice',provider,who,heard,category='info' if info else None)
            if sensitive and not stop:
                answer=speech.xml(c,speech.redacted(c))
            elif info:
                tail=' '+speech.word(c,7) if turn<3 else ''
                answer=speech.xml(c,info+tail,self.action(provider,turn+1) if tail else None)
            elif stop:
                answer=speech.xml(c,speech.preference_ack(c,who))
            elif correcting or speech.classify(heard)=='appointment':
                tail=' '+speech.correction(c) if turn<3 and not correcting else ''
                answer=speech.xml(c,speech.word(c,3)+tail,self.action(provider,turn+1) if tail else None)
            else:
                answer=speech.xml(c,speech.word(c,4))
            return self._save_reply(db,key,answer)

    def action(self,sid,n):
        return self.c['public_origin']+f'/v1/hear/{sid}/{n}'

    def dispatch(self,data):
        row=self.book.claim(data)
        sid=None
        result='unknown'
        try:
            if not self.live:
                result='rehearsed'
            elif row['channel']=='email':
                m=self.c['smtp']
                mid='<'+row['id']+'@'+m['sender'].split('@')[1]+'>'
                result=transport.submit_email(m,row['address'],row['subject'],row['body'],mid,self.mail)
            else:
                sent=self.twilio.submit(row)
                sid=sent.sid or None
                if sent.state=='accepted':
                    result='queued' if row['channel']=='voice' else 'accepted'
                elif sent.state in ('not_sent','rejected'):
                    result='failed'
        except Exception:
            # Network may have failed *after* the carrier accepted the request.
            result='unknown'
        return self.book.result(row['id'],sid,result)

    def owner(self,op,data):
        need(type(data) is dict)
        if op=='snapshot':
            result=self.book.snapshot(data.get('offset',0),data.get('address'),data.get('waiting') is True)
            if data.get('include_ai') is not True:
                return result
            # No endpoint, model name or credential is sent to the browser.
            if not self.live:
                mode='practice'
            elif 'receive_calls' not in self.c['enable'] or self.c['model']['share_text'] is not True:
                mode='off'
            else:
                mode='loopback' if self.c['model']['url'].lower().startswith('http://') else 'https'
            return dict(result,personal_ai=mode)
        if op=='draft':
            if data.get('channel') in ('sms','voice'):
                try:
                    _number(data.get('address'))
                except ValueError as e:
                    raise Problem("请核对号码及区号，不支持此号码") from e
            return self.book.draft(data)
        if op=='confirm':
            return self.dispatch(data)
        if op=='review':
            return self.book.review(data)
        if op=='practice':
            need(not self.live,"正式环境不能写入练习记录")
            return self.practice(data)
        raise Problem("无此操作")

    def practice(self,data):
        """Bounded fake calls/messages use the same controller as the signed routes."""
        kind=data.get('kind')
        if kind in ('pickup','reply'):
            job=data.get('id')
            need(isinstance(job,str) and re.fullmatch('[a-f0-9]{32}',job))
            with self.book.tx() as db:
                row=db.execute("SELECT * FROM journal WHERE id=? AND channel='voice' AND status='rehearsed'",(job,)).fetchone()
                need(row and not row['closed'],"请先选一个已演练的电话")
            f=dict(CallSid='CA'+job,Direction='outbound-api',From=self.c['twilio']['number'],To=row['address'])
            if kind=='pickup':
                digit=data.get('digit')
                need(digit in ('1','9',''))
                xml=self.outbound('/v1/choice/'+job,dict(f,Digits=digit))
            else:
                xml=self.outbound('/v1/reply/'+job,dict(f,SpeechResult=clean(data.get('text'),360)))
            phrases=' '.join(s.text for s in ET.fromstring(xml).findall('.//Say') if s.text)
            return {'answer':'模拟听筒 · '+(phrases or '通话结束，没有再播放留言。'),'id':job}
        need(kind in ('sms','voice'))
        text=clean(data.get('text'),360)
        seed=data.get('id')
        need(isinstance(seed,str) and re.fullmatch(r'[a-f0-9]{32}',seed))
        sid=('CA' if kind=='voice' else 'SM')+seed
        f={'From':'+12025550142'}
        if kind=='voice':
            correction=clean(data['correction'],360) if 'correction' in data else None
            need(not correction or (speech.classify(text)=='appointment' and not speech.protected(text)
                 and not speech.preference(text,channel='voice')),"请先给出普通预约需求")
            f.update(CallSid=sid,Direction='inbound')
            self.receive('/v1/voice',f)
            result=self.receive('/v1/hear/'+sid+'/1',dict(f,SpeechResult=text))
            if correction:
                result=self.receive('/v1/hear/'+sid+'/2',dict(f,SpeechResult=correction))
            feedback=ET.fromstring(result).findtext('.//Say')
        else:
            self.receive('/v1/sms',dict(f,Body=text,MessageSid=sid))
            feedback="短信已记入练习收件箱，未发出回复"
        return {'answer':feedback}
