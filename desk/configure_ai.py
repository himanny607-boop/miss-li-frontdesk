"""Configure a single local desk. No key belongs in argv, logs or the web page."""
from __future__ import annotations

import getpass
import json
from pathlib import Path
import os
import sys
import tempfile
import warnings

from . import settings as s
from .own_ai import target


def _private_input():
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise s.Problem('请在本机交互式终端运行。不要把密钥贴在命令或脚本里。')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            return getpass.getpass('输入自己的 API 密钥（隐藏输入，本机免密服务可直接回车）: ')
        except (getpass.GetPassWarning, OSError) as err:
            raise s.Problem('无法隐藏输入，未修改配置。') from err


def _commit(file, original, replacement):
    """Same directory and user. Refuse to overwrite a concurrent manual edit."""
    s.private(file)
    s.need(file.read_bytes()==original, '配置已被其他程序修改，请重新核对。')
    payload=(json.dumps(replacement,indent=2,ensure_ascii=False)+'\n').encode()
    s.need(len(payload)<=32768,'配置太大，原配置未改。')
    with tempfile.NamedTemporaryFile(dir=file.parent,delete=False) as f:
        pending=f.name
        try:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            os.unlink(pending)
            raise
    try:
        s.private(Path(pending))
        s.private(file)
        s.need(file.read_bytes()==original, '配置已被其他程序修改，请重新核对。')
        os.replace(pending,file)
    finally:
        Path(pending).unlink(missing_ok=True)


def configure(home, *, ask=input, secret=_private_input, tell=print):
    file=home/'config.json'
    s.need(file.exists(),'请先运行 --init，使用这家店自己的私有目录。')
    s.private(file)
    s.need(file.stat().st_size<=32768,'配置太大，未读取。')
    raw=file.read_bytes()
    c=s.parse(raw)
    s.need(type(c) is dict and type(c.get('model')) is dict and set(c['model'])=={'url','key','name','share_text'},'请先检查本店配置。')
    tell('本机设置，不连接任何服务。只改当前目录的文字模型，电话和邮箱开关保持不变。')
    tell('1  接自己的 AI   2  关闭并清除本店的模型配置   回车  退出')
    action=ask('选择: ').strip()
    if action not in ('1','2'):
        return False
    if action=='2':
        m={'url':'','key':'','name':'','share_text':False}
        if ask('确认清空文字模型配置请输入 2，其他输入取消: ').strip()!='2':
            return False
    else:
        tell('填写完整接口地址。支持 Chat Completions、Responses、Messages。')
        tell('本机示例 http://127.0.0.1:11434/v1/chat/completions')
        url=ask('只填地址，不含密钥或查询参数: ').strip()
        try:
            _,fmt=target(url)
        except ValueError as err:
            raise s.Problem('接口地址不符合要求，请看 SETUP.md。') from err
        name=ask('模型名称（使用自己账号可用的模型标识）: ').strip()
        s.need(s.line(name,120),'模型名称无效。')
        tell('接口类型 '+fmt+'，请自己核实地址、模型、计费账户及来电告知。')
        tell('启用后，仅本机没判断出的部分普通来电，会交给所填接口处理，最多 360 字。')
        tell('听写和说话仍走电话服务商。模型出错保留留言，不切换到平台账户。')
        if ask('确认这是自己信任、自己结算的接口请输入 1，其他输入取消: ').strip()!='1':
            return False
        key=secret()
        s.need(type(key) is str and (key=='' or (s.line(key,512) and key.isascii())), '密钥格式不符。')
        m={'url':url,'name':name,'key':key,'share_text':False}
        if type(c.get('enable')) is list and 'receive_calls' in c['enable'] and c.get('billing_acknowledged') is True:
            answer=ask('输入 1 允许本店下次正式接听时交给此模型分类，输入 2 仅保存不开启: ').strip()
            if answer not in ('1','2'):
                return False
            m['share_text']=answer=='1'
        else:
            tell('尚未启用正式接听，模型只保存，不会启用。')
            if ask('输入 2 保存，其他输入取消: ').strip()!='2':
                return False
    c['model']=m
    s.validate(c)
    _commit(file,raw,c)
    tell('本店文字模型设置已保存。'+('下次正式接听时允许处理。' if m['share_text'] else '文字共享已关闭。'))
    tell('没有连接服务商或验证可用性。')
    return True
