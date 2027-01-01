"""BYO Twilio. Book.claim reserves one immutable owner-approved item before this adapter can be called."""
import base64
import errno
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .speech import pickup
_API = "https://api.twilio.com"
_MAX_REPLY = 64 * 1024
_KINDS = {"sms": ("Messages", ("SM", "MM"), 1600), "call": ("Calls", ("CA",), 3000)}

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                      # every 3xx surfaces as HTTPError


def _build_opener():
    # own context: certificate and host name checks on, and no SSLKEYLOGFILE pickup
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_default_certs()
    # ProxyHandler({}) keeps environment and system proxies out
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(debuglevel=0,context=tls),
                                       _NoRedirect())



def _number(value) -> str:
    if not isinstance(value, str):
        raise ValueError("number must be a string")
    n = re.sub(r"[ ().\-]", "", value)
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", n):       # ASCII digits only
        raise ValueError("number must be E.164 (+country code and digits)")
    if n.startswith("+1") and (len(n) != 12 or n[2:5] == "900" or n[5:8] == "976"):
        raise ValueError("+1 number is malformed or premium-rate")
    return n


def _path(account_sid: str, kind: str, sid: str) -> str:
    return f"/2010-04-01/Accounts/{account_sid}/{_KINDS[kind][0]}/{sid}.json"


def _is_sid(kind: str, sid) -> bool:
    return isinstance(sid, str) and re.fullmatch("(?:%s)[0-9a-fA-F]{32}" % "|".join(_KINDS[kind][1]), sid) is not None


def receipt_url(account_sid: str, kind: str, value: str) -> str:
    """Accept a receipt path or URL only if it is exactly this account's resource on the fixed host."""
    if kind in _KINDS and isinstance(value, str):
        path = value[len(_API):] if value.startswith(_API + "/") else value
        sid = path.rsplit("/", 1)[-1].removesuffix(".json")
        if _is_sid(kind, sid) and path == _path(account_sid, kind, sid):
            return _API + path
    raise ValueError("not a receipt of this account on the fixed service host")



@dataclass(frozen=True, repr=False)
class Result:
    state: str                      # accepted | rejected | not_sent | unknown
    sid: str = ""
    receipt: str = ""               # always under the fixed host
    code: int = 0                   # provider error code, or HTTP status


class Client:
    def __init__(self,c,opener=None):
        self.c=c
        tw=c['twilio']
        self._sid=tw['account_sid']
        self._auth='Basic '+base64.b64encode((self._sid+':'+tw['auth_token']).encode()).decode()
        self._timeout=9
        self._opener=opener or _build_opener()

    def submit(self,row):
        kind={'voice':'call','sms':'sms'}[row['channel']]
        if not re.fullmatch(r'[a-f0-9]{32}',row['id']):
            raise ValueError('bad job')
        origin=self.c['public_origin']
        form={'From':_number(self.c['twilio']['number']),'To':_number(row['address']),
              'StatusCallback':origin+'/v1/receipt/'+row['id']}
        if kind=='sms':
            form['Body']=row['body']
        else:
            form['Twiml']=pickup(self.c,row['id'])
            form['StatusCallbackMethod']='POST'
            form['StatusCallbackEvent']=['initiated','ringing','answered','completed']
        url = f"{_API}/2010-04-01/Accounts/{self._sid}/{_KINDS[kind][0]}.json"
        request = urllib.request.Request(url, data=urllib.parse.urlencode(form,doseq=True).encode(), method="POST",
                                         headers={"Authorization": self._auth})
        try:
            with self._opener.open(request, timeout=self._timeout) as reply:
                raw = reply.read(_MAX_REPLY + 1)
        except urllib.error.HTTPError as exc:
            return self._refused(exc)
        except Exception as exc:
            return Result("not_sent" if _never_left(exc) else "unknown")
        try:
            if len(raw) > _MAX_REPLY:
                return Result("unknown")
            m = json.loads(raw)
            sid = m.get("sid")
            if (not _is_sid(kind, sid) or m.get("account_sid") != self._sid
                    or not isinstance(m.get("status"),str) or not m["status"]
                    or m.get("to") != form["To"] or m.get("from") != form["From"]):
                return Result("unknown")
            if m.get("uri") is not None:
                if receipt_url(self._sid, kind, m["uri"]) != _API + _path(self._sid, kind, sid):
                    return Result("unknown")
            if m.get("status") in ("failed", "undelivered", "canceled"):   # a 2xx that says it did not go
                return Result("rejected", sid, _API + _path(self._sid, kind, sid), _code(m.get("error_code")))
            expected = ({"accepted", "queued", "sending", "sent", "delivered"} if kind == "sms" else
                        {"queued", "initiated", "ringing", "in-progress", "completed"})
            if m["status"] not in expected:
                return Result("unknown")
            return Result("accepted", sid, _API + _path(self._sid, kind, sid))
        except Exception:                                        # unreadable receipt
            return Result("unknown")

    @staticmethod
    def _refused(exc) -> Result:
        status = exc.code
        try:
            code = _code(json.loads(exc.read(_MAX_REPLY)).get("code"),status)   # number only, never the message
        except Exception:
            code = status
        finally:
            exc.close()
        # 4xx is the provider's own no; 408, 3xx and 5xx leave it open
        return Result("rejected" if 400 <= status < 500 and status != 408 else "unknown", code=code)


def _code(value, default=0):
    n = int(value or 0)
    return n if 0 < n < 1_000_000 else default

def _never_left(exc) -> bool:
    """True only when the request certainly never reached the provider."""
    why = exc.reason if isinstance(exc, urllib.error.URLError) else None
    return (isinstance(why, (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError))
            or getattr(why, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH))
