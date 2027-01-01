"""Two independent loopback listeners. Only the webhook listener goes behind HTTPS."""
from contextlib import contextmanager
import hmac
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from .settings import ROOT,Problem,need,parse,private

FILES={'/':('index.html','text/html; charset=utf-8'),
       '/style.css':('style.css','text/css; charset=utf-8'),
       '/app.js':('app.js','text/javascript; charset=utf-8')}

@contextmanager
def single(home,live):
    """Prevent a second dispatcher from treating an active send as an interrupted one."""
    path=home/('live.lock' if live else 'demo.lock')
    if path.exists() or path.is_symlink():
        private(path)
    with path.open("a+b") as f:
        try:
            if os.name=='nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise Problem("此目录有其他实例正在运行") from exc
        yield

class Local(ThreadingHTTPServer):
    daemon_threads=False
    allow_reuse_address=False
    request_queue_size=16

    def __init__(self,port,desk,owner=True):
        self.desk=desk
        self.owner=owner
        self.key=secrets.token_urlsafe(32) if owner else None
        self.limit=threading.BoundedSemaphore(16)
        super().__init__(('127.0.0.1',port),Handler)
        self.origin='http://127.0.0.1:'+str(self.server_port)

    def process_request(self,request,address):
        if not self.limit.acquire(False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(9)
            super().process_request(request,address)
        except BaseException:
            self.limit.release()
            raise

    def process_request_thread(self,request,address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.limit.release()

    def handle_error(self,request,client_address):
        # Do not log credentials, transcripts or request metadata.
        pass

class Handler(BaseHTTPRequestHandler):
    server_version='Desk'
    sys_version=''
    def log_message(self,*args):
        pass

    def send_error(self,code,message=None,explain=None):
        self.reply(code,b'')

    def reply(self,code,body,ct='text/plain; charset=utf-8'):
        self.close_connection=True
        if isinstance(body,str):
            body=body.encode()
        self.send_response(code)
        self.send_header('Content-Type',ct)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Connection','close')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Permissions-Policy','microphone=(), camera=(), geolocation=()')
        self.send_header('Content-Security-Policy',
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(body)

    def once(self,name):
        values=self.headers.get_all(name,[])
        need(len(values)==1)
        return values[0]

    def local(self):
        return (self.server.owner and len(self.headers.get_all('Host',[]))==1 and
                self.headers.get('Host')==self.server.origin[7:])

    def do_GET(self):
        if not self.local() or self.path not in FILES:
            return self.reply(404,b'')
        name,ct=FILES[self.path]
        return self.reply(200,(ROOT/name).read_bytes(),ct)

    def body(self,ct):
        need(not self.headers.get_all('Transfer-Encoding') and not self.headers.get_all('Content-Encoding'))
        length=self.once('Content-Length')
        need(re.fullmatch('[0-9]{1,6}',length) and 0<int(length)<=65536)
        need(self.once('Content-Type').split(';')[0].strip().lower()==ct)
        data=self.rfile.read(int(length))
        need(len(data)==int(length))
        return data

    def answer(self,code,body):
        self.reply(code,json.dumps(body,ensure_ascii=False),'application/json; charset=utf-8')

    def do_POST(self):
        owner=self.server.owner
        try:
            if owner:
                auth=self.headers.get('Authorization','')
                if (not self.local() or self.headers.get_all('Origin',[])!=[self.server.origin]
                    or len(self.headers.get_all('Authorization',[]))!=1 or not auth.isascii()
                    or not hmac.compare_digest('Bearer '+self.server.key,auth)):
                    return self.answer(403,{'error':'请从当前启动窗口重新打开店主页'})
                need(re.fullmatch('/api/(snapshot|draft|confirm|review|practice)',self.path))
                data=parse(self.body('application/json').decode('utf-8'))
                return self.answer(200,self.server.desk.owner(self.path[5:],data))
            if not self.path.startswith('/v1/'):
                return self.reply(404,b'')
            sig=self.once('X-Twilio-Signature')
            raw=self.body('application/x-www-form-urlencoded')
            reply=self.server.desk.webhook(self.path,raw,sig)
            self.reply(200 if reply else 204,reply,'application/xml; charset=utf-8')
        except (Problem, ValueError, OverflowError, UnicodeError) as exc:
            if owner:
                self.answer(409,{'error':str(exc) if isinstance(exc,Problem) else '请重新核对输入'})
            else:
                self.reply(403,b'')
        except (ConnectionResetError,BrokenPipeError):
            return
        except Exception:
            if owner:
                self.answer(503,{'error':'本次结果待核实，请先刷新记录，勿重复发送'})
            else:
                self.reply(503,b'')
