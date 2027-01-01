#!/usr/bin/env python3
"""Run locally. No provider traffic occurs at startup or in practice mode."""
import argparse
import contextlib
import os
from pathlib import Path
import sqlite3
import sys
import threading
import webbrowser

if sys.version_info < (3,11):
    sys.exit("请安装 Python 3.11 或更高版本")
sys.path.insert(0,str(Path(__file__).resolve().parent))
from desk import settings
from desk.engine import Desk
from desk.web import Local,single

def main(argv=None):
    os.umask(0o077)
    parser=argparse.ArgumentParser(description='李秘书 · 通信前台')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--init',action='store_true',help='创建空白配置，已有配置不覆盖')
    modes.add_argument('--check',action='store_true',help='离线检查正式配置，不访问服务商')
    modes.add_argument('--test',action='store_true',help='用虚构账户和临时目录运行验收')
    modes.add_argument('--test-http',action='store_true',help='只用本机回环和虚构账户验收两个端口')
    modes.add_argument('--live',action='store_true',help='仅开启在私有配置中逐项允许的真实通道')
    parser.add_argument('--home',default='~/.miss-li/desk',help='每家店使用独立私有目录')
    parser.add_argument('--port',type=int,default=0,help='本机店主页端口，默认自动选择')
    parser.add_argument('--hooks',type=int,default=8061,help='仅把 HTTPS 回调转到这个本地端口')
    parser.add_argument('--open',action='store_true',help='打开当前电脑的默认浏览器')
    args=parser.parse_args(argv)
    if args.test or args.test_http:
        import unittest
        suite=unittest.defaultTestLoader.discover(str(settings.ROOT/'tests'),pattern='local_http.py' if args.test_http else 'test_*.py')
        return int(not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() or not suite.countTestCases())
    home=settings.directory(args.home)
    if args.init:
        settings.init(home)
        print('已写入空白配置。未连接任何服务。',home/'config.json')
        return 0
    c=settings.get(home,args.live or args.check)
    if args.check:
        print("配置格式通过，尚未实测账户、费用、来电、送达或声音。")
        return 0
    settings.need(0<=args.port<=65535 and 1<=args.hooks<=65535 and args.port!=args.hooks,
                  "店主页与回调端口必须不同")
    with single(home,args.live),contextlib.ExitStack() as stack:
        d=Desk(home,c,live=args.live)
        if args.live:
            print('正式模式，已允许',', '.join(c['enable']),'。服务商可能收费。')
            if set(c['enable'])-{'send_mail'}:
                hooks=stack.enter_context(Local(args.hooks,d,owner=False))
                threading.Thread(target=hooks.serve_forever,daemon=True).start()
                stack.callback(hooks.shutdown)
                print("只把配置域名的 /v1/ 转发到",hooks.origin)
        else:
            print('本机练习模式。没有接入真实通道，不拨号、不发送。')
        owner=stack.enter_context(Local(args.port,d))
        link=owner.origin+'/#'+owner.key
        print('店主私有入口，请勿转发、截图或公开映射',flush=True)
        if not args.open or not webbrowser.open(link):
            print(link,flush=True)
        print('保持此窗口运行，按 Ctrl+C 停止。',flush=True)
        try:
            owner.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except (settings.Problem,OSError,sqlite3.Error,OverflowError) as e:
        sys.exit(str(e) if isinstance(e,settings.Problem) else "启动失败，请检查数据目录、权限、端口和 Python 版本")
