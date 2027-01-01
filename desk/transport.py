"""Transport receipts and a single-recipient TLS mail submission."""
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate

def _hdr(v):
    return isinstance(v, str) and bool(v.strip()) and v.isprintable()

def is_address(v):
    """One ASCII mailbox, no display names or recipient lists."""
    if not _hdr(v) or not v.isascii() or len(v)>254 or v.count('@')!=1:
        return False
    local, domain = v.split('@')
    if len(local)>64 or not all(re.fullmatch(r"[a-zA-Z0-9_+!#$%&'*=/^~{}|?-]+",p)
                                for p in local.split(".")):
        return False
    return valid_host(domain)

def valid_host(host):
    return (_hdr(host) and host.isascii() and len(host)<=253 and "." in host
            and all(re.fullmatch("[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", p)
                    for p in host.split(".")))

def submit_email(config, to, subject, body, mid, client=None):
    try:
        host, port = config["host"], int(config["port"])
        user, password, sender = config["user"], config["password"], config["sender"]
    except (KeyError, TypeError, ValueError):
        return "failed"
    if not (valid_host(host) and 1 <= port <= 65535 and is_address(sender) and is_address(to)):
        return "failed"
    if not (_hdr(subject) and _hdr(mid) and isinstance(body, str) and body.strip()
            and len(body)<=12000 and len(subject)<=160 and mid.startswith("<")
            and mid.endswith(">") and is_address(mid[1:-1]) and _hdr(user) and _hdr(password)):
        return "failed"
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = sender, to, subject, mid
    msg["Date"] = formatdate(localtime=False,usegmt=True)
    msg.set_content(body, subtype="plain", charset="utf-8")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_default_certs()
    ctx.check_hostname, ctx.verify_mode = True, ssl.CERT_REQUIRED
    factory = client or smtplib.SMTP_SSL
    srv = None
    try:
        srv = factory(host, port, timeout=10, context=ctx)
        if user:
            srv.login(user, password)
    except Exception:
        if srv is not None:
            try: srv.close()
            except Exception: pass
        return "failed"
    res = "unknown"
    try:
        res = "failed" if srv.send_message(msg, from_addr=sender, to_addrs=[to]) else "accepted"
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
        res = "failed"
    except (smtplib.SMTPServerDisconnected, TimeoutError, OSError, smtplib.SMTPException):
        res = "unknown"
    finally:
        try: srv.quit()
        except Exception: pass
    return res


def transition(channel, old, incoming):
    """A carrier answering a call never establishes human handoff."""
    if not all(isinstance(x,str) for x in (channel,old,incoming)):
        return old
    spec = {
        'voice': (
            {'queued': 1, 'initiated': 2, 'ringing': 3, 'in-progress': 4, 'answered': 5},
            {'completed', 'busy', 'failed', 'no-answer', 'canceled'},
        ),
        'sms': (
            {'accepted': 1, 'queued': 2, 'sending': 3, 'sent': 4},
            {'delivered', 'undelivered', 'failed', 'canceled'},
        ),
        'email': (
            {},
            {'accepted', 'failed'},
        ),
    }
    if old == 'review':
        return 'review'
    if channel not in spec:
        return old
    ranks, finals = spec[channel]
    if incoming not in ranks and incoming not in finals:
        return old
    if incoming == old:
        return old
    if old in finals:
        return 'review' if incoming in finals else old
    if incoming in finals:
        return incoming
    return incoming if ranks[incoming] > ranks.get(old, 0) else old

