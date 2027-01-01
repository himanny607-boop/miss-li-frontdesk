"""Durable, installation-scoped record of requests, consent and provider receipts."""
from contextlib import contextmanager
import hashlib
from itertools import combinations
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from .settings import need, private, line, PHONE, Problem
from .transport import transition, is_address
from .speech import classify, preference, protected, private_request

SCHEMA = """
CREATE TABLE IF NOT EXISTS installation(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contacts(
 address TEXT PRIMARY KEY, no_sms INTEGER DEFAULT 0, no_voice INTEGER DEFAULT 0,
 no_contact INTEGER DEFAULT 0, revision INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS journal(
 id TEXT PRIMARY KEY, channel TEXT NOT NULL, direction TEXT NOT NULL, address TEXT NOT NULL,
 subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', category TEXT NOT NULL,
 status TEXT NOT NULL, provider TEXT UNIQUE, created INTEGER NOT NULL, modified INTEGER NOT NULL,
 revision INTEGER DEFAULT 1, closed INTEGER DEFAULT 0, consent INTEGER DEFAULT 0,
 approved INTEGER, attempted INTEGER, prefs INTEGER DEFAULT 0, fingerprint TEXT NOT NULL DEFAULT '',
 note TEXT NOT NULL DEFAULT '', next_at INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS by_time ON journal(modified);
CREATE INDEX IF NOT EXISTS by_contact ON journal(address);
CREATE TABLE IF NOT EXISTS conversations(
 job TEXT PRIMARY KEY, choice TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '',
 reply_kind TEXT NOT NULL DEFAULT '', reply_at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS replies(
 event TEXT PRIMARY KEY, answer TEXT NOT NULL, created INTEGER NOT NULL);
"""
CHANNELS={'voice':'place_calls','sms':'send_sms','email':'send_mail'}
BLOCKS={'all':'no_contact','sms':'no_sms','voice':'no_voice'}
def fresh():
    return secrets.token_hex(16)

def identity(c,blank=()):
    keys=[c['name'],c['twilio']['account_sid'],c['twilio']['number'],c['smtp']['sender']]
    return hashlib.sha256(json.dumps(['' if i in blank else v for i,v in enumerate(keys)]).encode()).hexdigest()

def scope(c,seen=None):
    """Add a missing identity when its channel opens. Never reassign a stored value."""
    inactive=set()
    if not set(c["enable"])-{"send_mail"}:
        inactive.update((1,2))
    if "send_mail" not in c["enable"]:
        inactive.add(3)
    if seen is None:
        return identity(c,inactive)
    # Older releases store just the digest, without a list of active channels.
    # Try only blanking optional fields, never blanking the shop name.
    for count in range(4):
        for blank in combinations((1,2,3),count):
            if identity(c,blank)==seen:
                return identity(c,inactive.intersection(blank))
    raise Problem("店名、通信账户、号码或发件地址与本店记录不符。请恢复原配置，停用通道只从 enable 移除。")

def inspect_scope(home,c):
    """Read installation metadata only. No drafts, contact rows or pending sends are changed."""
    path=home/'desk.sqlite3'
    for ext in ('','-wal','-shm','-journal'):
        p=path.with_name(path.name+ext)
        if p.is_symlink() or p.exists():
            private(p)
            need(not ext or not p.stat().st_size,
                 "数据库正在使用或上次写入未收尾。请先核实原实例和完整备份，再做检查。")
    if not path.exists():
        return '新目录，还没有正式记录'
    try:
        # SQLite query only. Close even if the stored schema is not supported.
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=1)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            row=db.execute("SELECT value FROM installation WHERE key='scope'").fetchone()
        finally:
            db.close()
    except (sqlite3.Error,OSError) as exc:
        raise Problem("正式记录暂时无法读取，请核对文件权限和完整备份。未改动记录。") from exc
    need(row and isinstance(row[0],str) and row[0],"正式记录缺少门店标识，请核对备份")
    return '下次正式启动会在本店补接新通道' if scope(c,row[0])!=row[0] else '与本店记录一致'

def address_ok(v,kind):
    return isinstance(v,str) and bool(is_address(v) if kind=='email' else PHONE.fullmatch(v))

def clean(value,limit):
    need(isinstance(value,str) and value.strip() and len(value)<=limit and not any(
        not (x.isprintable() or x in '\n\r\t') for x in value), "内容为空、过长或含控制字符")
    return value.strip()

def allowed(c,key):
    return key in c['enable']

def public_row(row):
    return {k:row[k] for k in ('id','channel','direction','address','subject','body','category','status',
                                'created','modified','revision','closed','note','next_at')}

def reason(row):
    if row['closed']:
        return ''
    if row['direction']=='in':
        if row['category']=='preference':
            return '仅核对联系偏好'
        if row['category']=='concern':
            return '先核对售后诉求和处理人'
        if row['category']=='appointment':
            return '核对原单、时间和授权，尚未确认预约'
        if row['status'] in ('missed','started'):
            return '来电未留清楚内容，先查接待记录'
        if row['category']=='info':
            return '已生成答复，请核对是否还有其他需求'
        return '查看留言，确认还差什么'
    return {
        'draft':'核对收件人和内容后再决定',
        'unknown':'结果不明，先查服务商记录，切勿重发',
        'submitting':'正在提交，勿重复操作',
        'review':'回执冲突，核对服务商记录',
        'failed':'提交失败，请核对配置或号码',
        'undelivered':'短信未送达，请核对原因',
        'no-answer':'无人接听，保留待办',
        'busy':'占线，保留待办',
        'completed':'线路已结束，人工接听与办理结果待核',
        'received':'已收件','rehearsed':'仅完成本地演练，没有拨号或发送',
        'canceled':'已取消',
        'delivered':'服务商报告短信已送达',
    }.get(row['status'],'邮件服务已接收，未证实送达' if row['channel']=='email' else '等待后续回执')

class Book:
    def __init__(self, home, c, live=False, clock=time.time):
        self.live=live
        self.config=c
        self.clock=clock
        self.path=home/('desk.sqlite3' if live else 'demo.sqlite3')
        self.lock=threading.RLock()
        for ext in ('','-wal','-shm','-journal'):
            p=self.path.with_name(self.path.name+ext)
            if p.is_symlink() or p.exists():
                private(p)
        fresh_file=not self.path.exists()
        if fresh_file:
            os.close(os.open(self.path,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600))
        with self.tx() as db:
            for sql in SCHEMA.split(';'):
                if sql.strip():
                    db.execute(sql)
            if fresh_file:
                db.execute("INSERT INTO installation VALUES ('scope',?)",(scope(c),))
            row=db.execute("SELECT value FROM installation WHERE key='scope'").fetchone()
            need(row and isinstance(row[0],str) and row[0],"正式记录缺少门店标识，请核对备份")
            seen=row[0]
            target=scope(c,seen)
            if seen!=target:
                db.execute("UPDATE installation SET value=? WHERE key='scope'",(target,))
            # A crash during a submission is not a confirmed failure. Never retry it automatically.
            db.execute("UPDATE journal SET status='unknown',revision=revision+1 WHERE status='submitting'")

    def now(self):
        return int(self.clock())

    @contextmanager
    def tx(self):
        with self.lock:
            db=sqlite3.connect(self.path,timeout=6,isolation_level=None)
            db.row_factory=sqlite3.Row
            try:
                db.execute('BEGIN IMMEDIATE')
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

    def prefs(self,db,address):
        db.execute("INSERT OR IGNORE INTO contacts (address) VALUES (?)",(address,))
        return db.execute("SELECT * FROM contacts WHERE address=?",(address,)).fetchone()

    def set_pref(self,db,address,change):
        if not address or not change:
            return
        p=self.prefs(db,address)
        col=BLOCKS.get(change,'no_sms')
        value=int(change!='resume_sms')
        if p[col]!=value:
            db.execute('UPDATE contacts SET '+col+'=?,revision=revision+1 WHERE address=?',(value,address))
            return True

    @staticmethod
    def permitted(p,kind):
        return not (p['no_contact'] or kind=='sms' and p['no_sms'] or kind=='voice' and p['no_voice'])

    def inbound(self,db,kind,provider,address,text,category=None,state='received',opt=''):
        """Only called inside a receipt transaction. Keep one task per provider call/message."""
        now=self.now()
        existing=db.execute('SELECT * FROM journal WHERE provider=?',(provider,)).fetchone()
        if existing:
            need(existing['direction']=='in' and existing['channel']==kind and existing['address']==address,
                 "会话归属不符")
            if kind!='voice' or state=='started':
                return existing['id']
        if address:
            self.prefs(db,address)
        hold=private_request(text)
        change=preference(text,opt,kind)
        if change:
            self.set_pref(db,address,change)
            text={'all':'要求停止联系','sms':'要求停止短信','voice':'要求停止电话',
                  'resume_sms':'收到重新订阅请求，仍需核实许可'}[change]
            category='preference'
        elif protected(text):
            category='protected'
            text='可能含有私密信息，未保存正文'
        text=text[:4000]
        category=category or classify(text)
        if existing:
            # A privacy withdrawal in the same call removes the preceding
            # text from the owner view. It does not erase independent records.
            old='' if hold else existing['body']
            if old and existing['category']=='appointment' and text and not change:
                # The transcription is a request, never a confirmed appointment.
                tail='\n最后补充 · '+text
                merged=old[:max(0,4000-len(tail))]+tail
            else:
                merged=(old+'\n'+text if old and text else old or text)[:4000]
            if not hold and existing['category'] in ('appointment','concern','preference') and category not in ('preference','concern'):
                category=existing['category']
            db.execute('''UPDATE journal SET body=?,category=?,modified=?,status=?,revision=revision+1,
                          closed=0,next_at=0 WHERE id=?''',(merged,category,now,state,existing['id']))
            return existing['id']
        k=fresh()
        db.execute('''INSERT INTO journal(id,channel,direction,address,body,category,status,provider,created,modified)
                VALUES(?,?,'in',?,?,?,?,?,?,?)''',(k,kind,address,text,category,state,provider,now,now))
        return k

    def draft(self,data):
        kind=data.get('channel')
        need(isinstance(kind,str) and kind in CHANNELS and allowed(self.config,CHANNELS[kind]),"未开放此通道")
        address=data.get('address')
        need(address_ok(address,kind),"请填写一个邮箱地址或带国家区号的号码")
        need(address!=self.config['twilio']['number'],"不能拨发给本店号码")
        subject=data.get('subject','') if kind=='email' else ''
        need(kind!='email' or line(subject,160),"邮件必须填写单行主题")
        body=clean(data.get('body'),{'email':12000,'voice':320,'sms':800}[kind])
        if self.live and kind=='voice':
            need(not protected(body),"这段话可能含私密信息，不能用自动电话转达")
        k=data.get('id')
        need(isinstance(k,str) and re.fullmatch('[a-f0-9]{32}',k),"草稿编号无效")
        at=self.now()
        fp=hashlib.sha256(json.dumps([kind,address,subject,body]).encode()).hexdigest()
        with self.tx() as db:
            row=db.execute('SELECT * FROM journal WHERE id=?',(k,)).fetchone()
            if row:
                need(row['direction']=='out' and row['fingerprint']==fp,"请重新建立草稿")
                return public_row(row)
            p=self.prefs(db,address)
            need(self.permitted(p,kind),"该客户已拒绝此种联系")
            db.execute("""INSERT INTO journal(id,channel,direction,address,subject,body,category,status,created,
                           modified,prefs,fingerprint) VALUES(?,?,'out',?,?,?,'message','draft',?,?,?,?)""",
                       (k,kind,address,subject,body,at,at,p['revision'],fp))
            return public_row(db.execute("SELECT * FROM journal WHERE id=?",(k,)).fetchone())

    def current(self,db,data):
        need(isinstance(data.get('id'),str) and type(data.get('revision')) is int)
        row=db.execute('SELECT * FROM journal WHERE id=?',(data['id'],)).fetchone()
        need(row and row['revision']==data['revision'],"记录已更新，请刷新后核对")
        return row

    def review(self,data):
        with self.tx() as db:
            row=self.current(db,data)
            action=data.get("action")
            need(action in ('close','snooze','reopen','note','block'),'未知操作')
            now=self.now()
            due=0
            note=row['note']
            closed=row["closed"]
            status=row['status']
            if action=='close':
                need(not closed and status!='submitting',"已结案或正在提交")
                closed=1
                if status=='draft':
                    status='canceled'
            elif action=='reopen':
                need(closed and status!='canceled',"已撤销的草稿不能恢复")
                closed=0
            elif action=='snooze':
                delay=data.get('after')
                need(not closed and type(delay) is int and delay in (3600,86400,259200))
                due=now+delay
            elif action=='block':
                need(row['address'] and not closed,"没有可用联系地址")
                self.set_pref(db,row['address'],'all')
                note="店主已标记禁止联系"
            else:
                note=clean(data.get("note"),360)
                due=row['next_at']
            db.execute("""UPDATE journal SET status=?,note=?,next_at=?,modified=?,closed=?,revision=revision+1
                       WHERE id=?""",(status,note,due,now,closed,row['id']))
            return {'ok':True}

    def claim(self,data):
        """Reserve once, under the same lock as STOP and the per-day local attempt cap."""
        with self.tx() as db:
            row=self.current(db,data)
            need(row['direction']=='out' and row['status']=='draft' and not row['closed'],"草稿已处理")
            now=self.now()
            need(data.get('consent') is True and data.get('confirmed') is True
                 and data.get('address')==row['address'] and data.get('live') is self.live,"请核实收件人、许可和费用")
            need(0<=now-row['created']<900,"草稿已超过 15 分钟，请重新核对")
            need(allowed(self.config,CHANNELS[row['channel']]),"通道已暂停")
            if self.live and row['channel']=='voice':
                need(not protected(row['body']),"请重新核对电话内容中的私密信息")
            p=self.prefs(db,row['address'])
            need(p['revision']==row['prefs'] and self.permitted(p,row['channel']),"联系偏好已变化，请勿沿用旧草稿")
            count=db.execute("SELECT count(*) FROM journal WHERE attempted>=?",(now//86400*86400,)).fetchone()[0]
            need(count<self.config['daily_attempts'],"今日主动发送次数已用完")
            db.execute("""UPDATE journal SET status='submitting',attempted=?,approved=?,consent=1,modified=?,
                          revision=revision+1 WHERE id=?""",(now,now,now,row['id']))
            return dict(row)

    def result(self,k,provider,incoming,*,receipt=False,address=None,kind=None):
        with self.tx() as db:
            row=db.execute("SELECT * FROM journal WHERE id=? AND direction='out' AND attempted IS NOT NULL",(k,)).fetchone()
            need(row is not None,"没有这条发送记录")
            if receipt:
                need(row['address']==address and row['channel']==kind and provider,"回执不匹配")
            prior=row['provider']
            need(not prior or not provider or provider==prior,"服务商编号不匹配")
            if provider:
                need(not db.execute('SELECT 1 FROM journal WHERE provider=? AND id<>?',(provider,k)).fetchone(),"重复编号")
            old=row["status"]
            state=transition(row['channel'],old,incoming)
            # A signed answer or a keypress contradicts "busy"/"no-answer".
            # Keep the transport ordering rules, but flag the job for owner review.
            if receipt and kind=='voice' and {old,incoming} & {'busy','no-answer'}:
                if {old,incoming} & {'answered','in-progress'} or db.execute(
                        "SELECT 1 FROM conversations WHERE job=? AND choice IN ('listen','stop')",(k,)).fetchone():
                    state='review'
            if incoming=='rehearsed' and not self.live and not receipt:
                state='rehearsed'
            if old=='submitting' and state==old:
                state='unknown'
            if (prior or not provider) and old==state:
                return public_row(row)
            reopen=state in ('unknown','review','failed','no-answer','busy','undelivered') and old!=state
            db.execute("""UPDATE journal SET status=?,provider=?,modified=?,revision=revision+1,
                        closed=CASE WHEN ? THEN 0 ELSE closed END,
                        next_at=CASE WHEN ? THEN 0 ELSE next_at END WHERE id=?""",
                        (state,prior or provider,self.now(),reopen,reopen,k))
            return public_row(db.execute('SELECT * FROM journal WHERE id=?',(k,)).fetchone())

    def snapshot(self,offset=0,address=None,waiting=False):
        need(type(offset) is int and 0<=offset<=1000000)
        need(address is None or isinstance(address,str) and len(address)<=254)
        now=self.now()
        with self.tx() as db:
            filters=[]
            values=[]
            if address is not None:
                filters.append('j.address=?')
                values.append(address)
            if waiting:
                filters.append('j.closed=0 AND j.next_at<=?')
                values.append(now)
            q="""SELECT j.*,c.no_sms,c.no_voice,c.no_contact, v.choice,v.reply,v.reply_kind FROM journal j
                 LEFT JOIN contacts c ON j.address=c.address LEFT JOIN conversations v ON v.job=j.id"""
            if filters:
                q+=' WHERE '+' AND '.join(filters)
            q+=' ORDER BY j.modified DESC,j.rowid DESC LIMIT 61 OFFSET ?'
            records=db.execute(q,(*values,offset)).fetchall()
            rows=[]
            for row in records[:60]:
                view=public_row(row)
                view.update(step=reason(row),no_sms=bool(row['no_sms']),no_voice=bool(row['no_voice']),
                            no_contact=bool(row['no_contact']))
                if row['choice']:
                    view.update(choice=row['choice'],reply=row['reply'],reply_kind=row['reply_kind'])
                    if row['reply'] and not row['closed'] and row['status']!='review':
                        view['step']='对方有新回复，请先核对，再决定下一步'
                rows.append(view)
            count=db.execute("SELECT COUNT(*) FROM journal WHERE closed=0 AND next_at<=?",(now,)).fetchone()[0]
            opened=db.execute("SELECT COUNT(*) FROM journal WHERE closed=0").fetchone()[0]
            usage=db.execute("SELECT COUNT(*) FROM journal WHERE attempted>=?",(now//86400*86400,)).fetchone()[0]
            total=db.execute("SELECT COUNT(*) FROM journal").fetchone()[0]
        return dict(shop=self.config["name"],live=self.live,enable=self.config['enable'],now=now,
                    daily=self.config['daily_attempts'],used=usage,total=total,open=opened,due=count,
                    more=len(records)>60,rows=rows,locale=self.config['locale'])
