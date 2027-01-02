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
from desk.book import inspect_scope
from desk.web import Local,single

def listen(stack,port,owner):
    try:
        return stack.enter_context(Local(port,None,owner=owner))
    except OSError as exc:
        msg=("店主页端口不可用，去掉 --port 让本机自动选择。" if owner else
             "回调端口不可用。请为不同门店选择不同的 --hooks 端口，并核对各店的 /v1/ 代理目标。")
        raise settings.Problem(msg) from exc

def main(argv=None):
    os.umask(0o077)
    parser=argparse.ArgumentParser(description='李秘书 · 通信前台')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--init',action='store_true',help='创建空白配置，已有配置不覆盖')
    modes.add_argument('--my-ai',action='store_true',help='在终端设置或移除本店自己的文字模型，不连接服务商')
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
    if args.my_ai:
        from desk.configure_ai import configure
        try:
            with single(home,True):
                if not (home/'config.json').exists():
                    if input('还没有本店配置。输入 1 新建空白模板，其他输入退出: ').strip()!='1':
                        print('未创建配置。')
                        return 0
                    settings.init(home)
                    print('已创建空白模板。所有真实通道都保持关闭。')
                changed=configure(home)
        except (KeyboardInterrupt,EOFError):
            changed=False
        if not changed:
            print("未更改文字模型。")
        return 0
    c=settings.get(home,args.live or args.check)
    needs_hooks=args.live or args.check
    needs_hooks=needs_hooks and bool(set(c['enable'])-{'send_mail'})
    settings.need(0<=args.port<=65535 and 1<=args.hooks<=65535 and (not needs_hooks or args.port!=args.hooks),
                  "请检查端口范围。店主页与回调端口必须不同")
    if args.check:
        print("配置格式通过。"+inspect_scope(home,c)+"。")
        labels=dict(receive_calls="接电话",receive_sms="收短信",place_calls="打电话",send_sms="发短信",send_mail="发邮件")
        print("已选通道", "、".join(labels[k] for k in settings.CHANNELS if k in c["enable"]))
        if needs_hooks:
            print("仅将本店 /v1/ 转发到本机回调端口",args.hooks,"，勿公开店主页。")
        else:
            print("只发邮件，无需公网回调。")
        if "send_sms" in c["enable"] and "receive_sms" not in c["enable"]:
            print("请先配置 receive_sms 和入站回调。否则本店看不到客户回复的退订。")
        if set(c["enable"]) & {"send_mail","place_calls","send_sms"}:
            print("每日主动提交次数上限",c["daily_attempts"],"。它不能限制账单金额。")
        print("来电文字模型已允许" if c["model"]["share_text"] else "来电文字模型已关闭")
        print("未启动真实通道，未连接服务商。尚未实测端口占用、账户、费用、来电、送达或声音。")
        return 0
    with single(home,args.live),contextlib.ExitStack() as stack:
        if args.live:
            settings.need(settings.get(home,True)==c, '本店配置刚有变化，请核实后重新启动。')
        # Reserve both sockets before adding any new account to the store.
        hooks=listen(stack,args.hooks,False) if needs_hooks else None
        owner=listen(stack,args.port,True)
        d=Desk(home,c,live=args.live)
        owner.desk=d
        if args.live:
            print('正式模式，已允许',', '.join(c['enable']),'。服务商可能收费。')
            if hooks:
                hooks.desk=d
                threading.Thread(target=hooks.serve_forever,daemon=True).start()
                stack.callback(hooks.shutdown)
                print("只把配置域名的 /v1/ 转发到",hooks.origin)
        else:
            print('本机练习模式。没有接入真实通道，不拨号、不发送。')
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
