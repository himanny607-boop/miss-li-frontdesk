"""One private directory, one business. There are no platform defaults."""
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from .transport import is_address, valid_host
from .speech import REGIONAL_VOICES

ROOT = Path(__file__).resolve().parent.parent
LANGUAGES = ('zh-CN','yue-HK','en-US','en-GB','es-MX')
CHANNELS = ('receive_calls','receive_sms','place_calls','send_sms','send_mail')
PHONE = re.compile(r"\+[1-9][0-9]{7,14}")

class Problem(ValueError):
    """A public explanation with no values from a secret or provider error."""

def need(condition, message="请检查所填内容"):
    if not condition:
        raise Problem(message)

def line(value, limit=160):
    return (type(value) is str and 0 < len(value) <= limit and value.isprintable()
            and value.strip() == value and not any(c in value for c in "\r\n\t"))

def parse(data):
    def pairs(items):
        result = dict(items)
        need(len(items)==len(result), "有重复字段")
        return result
    try:
        return json.loads(data, object_pairs_hook=pairs)
    except (TypeError, ValueError, RecursionError) as err:
        raise Problem("请检查 JSON 格式或重复字段") from err

def private(p, directory=False):
    st = p.lstat()
    need((stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1),
         "仅支持独立的本地目录及普通文件")
    if os.name == 'posix':
        need(st.st_uid == os.getuid() and not stat.S_IMODE(st.st_mode)&0o077,
             "数据目录仅限本人访问，目录用 700，配置和数据库用 600")

def directory(path):
    p = Path(path).expanduser().absolute()
    need(not p.is_symlink() and not p.resolve().is_relative_to(ROOT),
         "数据目录请放在源码目录外，不能使用链接")
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(p, True)
    return p.resolve()

def init(home):
    f = home/'config.json'
    need(not f.exists(), "已有配置，未覆盖")
    with os.fdopen(os.open(f,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as out:
        out.write((ROOT/'example.json').read_bytes())

def validate(c):
    template = parse((ROOT/'example.json').read_bytes())
    need(type(c) is dict and set(c)-{"voice"}==set(template), "配置字段不全或有未知字段，请对照 example.json")
    for k in ['smtp','twilio','model']:
        need(type(c[k]) is dict and set(c[k])==set(template[k]), "请核对通信和模型配置")
    need(line(c['name'],48) and c['locale'] in LANGUAGES, "请核对店名及语言")
    if 'voice' in c:
        need(type(c['voice']) is str and c['voice'] in REGIONAL_VOICES[c['locale']],
             "音色与接听地区不匹配，请查看 SETUP.md")
    for k in ['hours','location']:
        need(c[k]=='' or line(c[k],160), "营业时间和地址请使用单行文字")
    on = c["enable"]
    need(type(on) is list and all(x in CHANNELS for x in on) and len(set(on))==len(on), "通道名称有误")
    need(type(c['billing_acknowledged']) is bool and (not on or c['billing_acknowledged']),
         '请先核对谁承担通信和模型费用，确认后再开启真实通道')
    count = c["daily_attempts"]
    need(type(count) is int and 0<=count<=100, "每日主动发送次数应为 0 到 100")
    if set(on) & {'send_mail','place_calls','send_sms'}:
        need(count > 0, "请先设置每日主动发送次数")
    need(isinstance(c["public_origin"],str) and all(type(x) is str for x in c["twilio"].values()) and
         all(type(x) is str for k,x in c['smtp'].items() if k!='port') and type(c["smtp"]["port"]) is int and
         all(type(x) is str for k,x in c['model'].items() if k!='share_text'),"请对照示例检查字段类型")
    if set(on)-{'send_mail'}:
        t=c['twilio']
        need(line(t['number'],16) and PHONE.fullmatch(t['number']), "请填写自己的 E.164 号码")
        need(line(t['account_sid']) and re.fullmatch(r'AC[0-9a-fA-F]{32}',t['account_sid'])
             and line(t['auth_token']) and t['auth_token'].isascii() and len(t['auth_token'])>=24,
             "请检查 Twilio 账户和凭据")
        public=c['public_origin']
        need(line(public,255) and public.startswith("https://") and valid_host(public[8:])
             and public.lower()==public, "公网域名须用小写 https:// 域名，不含路径、端口或末尾斜杠")
    if 'send_mail' in on:
        s=c['smtp']
        need(valid_host(s['host']) and type(s['port']) is int and 1<=s['port']<=65535 and
             line(s['user'],254) and line(s['password'],512) and is_address(s['sender']), "请检查 SMTP SSL 配置")
    m=c['model']
    need(type(m['share_text']) is bool, "请明确是否允许模型处理来电文字")
    if m['share_text']:
        need('receive_calls' in on and line(m['name'],120) and line(m['url'],512)
             and (m['key']=='' or line(m['key'],512) and m['key'].isascii()),"请核对来电文本模型配置")
        try:
            p=urlsplit(m['url'])
            need(not p.username and not p.password and not p.query and not p.fragment
                 and p.path.endswith('/chat/completions') and p.hostname and
                 (p.scheme=='https' and valid_host(p.hostname)
                  or p.scheme=='http' and p.hostname in ('127.0.0.1','::1','localhost'))
                 and (p.port is None or p.port > 0), "模型需用 HTTPS 或本机回环地址")
        except ValueError as err:
            raise Problem("模型地址无效") from err
    return c

def get(home, live):
    if live:
        file=home/'config.json'
        need(file.exists(), "找不到配置，请先运行 --init")
        private(file)
        need(file.stat().st_size<=32768, "配置过大")
        c=validate(parse(file.read_bytes()))
        need(c['enable'], "没有已开启的通道，维持练习模式")
    else:
        c=parse((ROOT/'example.json').read_bytes())
        c.update(enable=list(CHANNELS),daily_attempts=30)
    return c
