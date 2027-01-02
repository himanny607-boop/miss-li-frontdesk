# 把自己的号码和邮箱接进来

第一次请先按 [本机演练](README.md) 走一遍。正式接入会改变外部通话或短信的接收方式，可能产生费用。请先用您有权操作的测试号码和收件端，保留原先的接听和短信配置。

## 一家店一个目录

在程序目录打开终端。Windows 可以把下文的 `python3` 换成 `py -3`。

```sh
python3 -IB start.py --init
```

首次会在用户目录的 `.miss-li/desk/config.json` 写入一份空白模板，不会覆盖已有配置。请只改这份私有文件。另一个门店用另一套目录、独立号码与凭据，并给每条命令加同样的 `--home` 参数。不要把数据放在源码、同步盘、公开网站或网络共享里。

用纯文本编辑器打开私有配置，保留示例中所有字段。JSON 不允许注释、重复键和末尾多余的逗号。不要把配置截图发给别人。

| 字段 | 怎么填 |
| --- | --- |
| `name` | 顾客听到的店名。将示例店名、营业时间、地址一起换掉 |
| `hours`、`location` | 店主愿意公开的单行原话。写清时区、节假日和例外。留空时只收留言 |
| `locale` | `zh-CN`、`yue-HK`、`en-US`、`en-GB` 或 `es-MX`。上面三段店铺文字也要用对应的语言 |
| `enable` | 只列必需的通道。接电话 `receive_calls`，收短信 `receive_sms`，打电话 `place_calls`，发短信 `send_sms`，发邮件 `send_mail`。空数组默认全关 |
| `daily_attempts` | 所有主动通道合计的每日提交次数，按 UTC 自然日。仅接收可为 0。需要主动联系时，从 1 开始，最高 100 |
| `billing_acknowledged` | 核实付款账户、外部服务费和权限后由店主设为 `true`。勾选不会向服务商证明付款人身份 |
| `public_origin` | 使用电话或短信时填写 HTTPS 域名，如 `https://desk.example.org`。全部小写，不填末尾斜杠、端口、路径或参数 |
| `twilio` | 自己账户的 `account_sid`、用于请求验签的 `auth_token`、本店 `number`。号码必须含 + 和国家区号，后接 8 至 15 位数字，不含空格、括号和分机。不要填写应用密钥或测试凭据替代签名令牌 |
| `smtp` | 邮件服务商的 `host`、隐式 TLS 端口 `port`（通常 465）、`user`、专用密码 `password`、获准发信的地址 `sender`。不支持只提供 STARTTLS、网页登录或 OAuth 的服务器 |
| `model` | 保持 `share_text` 为 `false` 可跳过模型，其他字段保留示例值。需要模型时见下文 |

**先看谁付费。** [Twilio 子账户的费用由对应主账户承担](https://www.twilio.com/docs/iam/api/subaccounts#billing)。给商户分配子账户不能证明商户自己付款。使用自己持有、自己结算的服务账户，按自身需求限制目的地和支出。次数限制只管本地主动提交。接听、短信拆段、长途、号码月租、模型等仍可能收费。服务商的用量提醒无法保证硬性预算上限。

## 先单独试一项

- **只接来电和收短信** 可先设 `"enable": ["receive_calls", "receive_sms"]`，主动次数为 0。
- **只发邮件** 可设 `"enable": ["send_mail"]`，主动次数设为 1。只需店铺、SMTP、费用确认，不需要公网域名、电话和模型。
- **需要外拨或发短信** 按需加入 `place_calls` 或 `send_sms`，同一时间开启 `receive_sms` 处理退订。确认收件方同意、号码已合规注册并符合当地联系时间、自动外呼及录转要求。不可用来绕过拒收、发送营销群发或拨打紧急电话。

核对完后运行

```sh
python3 -IB start.py --check
python3 -IB start.py --live --open
```

`--check` 核对配置格式、已保存的门店标识和端口参数，列出启用的通道以及主动提交次数上限。它不会改数据库、占用端口或连接服务商。看到通过，仍需核实回调、权限和费用。`--live` 才打开配置中列出的真实通道。右上角会显示“正式 · 可能计费”。每次主动联系都要在本机检查草稿、对象、许可和费用，15 分钟后旧草稿失效。仅改文件不会热更新，需停止并重新启动。

## 分步接入和停用

例如，您已经用邮箱发信，现在要增加来电。

1. 先停机并备份整个私有目录。保留原店名、邮箱和 `--home` 路径。填写自己的电话账户、号码和域名，在 `enable` 里给 `send_mail` 加上 `receive_calls`。如果要收短信，再加 `receive_sms`。
2. 运行 `--check`。看到“补接新通道”，说明这家店原来留空的账户信息将在下次正式启动时填入。请再对照服务商后台核对号码归属和费用。正式启动之前仍可恢复原配置。
3. 若本机还有另一家店，使用独立的号码、目录和域名，并在检查和启动两条命令中给第二家店加 `--hooks 8062`。把第二个域名的回调转到对应的端口。端口已被占用时，程序会在写入新账户之前停止。
4. 正式启动，验证通道后再切换真实流量。先接电话后加邮箱也一样。停用某项时从 `enable` 移除，保留原有的店名、账户标识、号码和发件地址。只要旧版曾记过这些值，即使当时没开通也要保留。
5. 若发短信，请先接好收短信回调并验证退订能入账。在程序停机或收信关闭期间，先去服务商核对是否有新的退订，再决定是否联系。

如果要换店、换已记录的号码或发件地址，请先停机备份，核实原门店的拒收、已发送和待办记录。这个版本不提供跨店合并。切勿借用别家店的数据目录。

### 先停新外拨，再等原通话结束

从 `enable` 移除 `place_calls` 可以停止新外拨。要接收已拨出电话的拒联按键和状态回执，请保留原账户、号码、回调地址和密钥，保持至少一项电话或短信功能开启，且让原回调入口持续可达。暂停后，旧通话按 1 不会再播报原消息，按 9 仍可记录拒接。收新短信还需要 `receive_sms`。只开邮件时不启动回调端口。

若回调曾中断，恢复前须手动核对拒联与未决回执。程序不会自动补拉服务商的历史记录。

## 电话和短信的 HTTPS 入口

运行机器必须能稳定联网。店主页始终只在本机使用，端口默认随机。回调端口默认是 `127.0.0.1:8061`，可用 `--hooks 8062` 等参数改动。**只把公网域名下的 /v1/ POST 回调转给回调端口。不要对外公开店主页、配置、整个目录或 /api/。**

以下为已有 Caddy 的示例。程序不会安装它、修改域名或创建证书。换用自己的专用域名，并配置 TLS、请求限速、访问限制和日志脱敏。

```caddyfile
desk.example.org {
    @hooks {
        method POST
        path /v1/*
    }
    handle @hooks {
        request_body {
            max_size 64KB
        }
        reverse_proxy 127.0.0.1:8061
    }
    handle {
        respond 404
    }
}
```

不要改写路径。不要在代理中记录表单、正文、签名、URL 标识或请求头。验签使用配置中的域名、原始路径和表单值。要在服务商管理页保存原有设置，分别配置所需项目。

| 用途 | 在 Twilio 填写 |
| --- | --- |
| A call comes in | Webhook，HTTP POST，`https://desk.example.org/v1/voice` |
| A message comes in | Webhook，HTTP POST，`https://desk.example.org/v1/sms` |

接听下一轮、外拨收听选择、语音回复和状态回执均由程序在 `/v1/` 下生成。不要填测试账号或关闭验签。若号码受 Messaging Service、Studio Flow、TwiML App、其他路由或回退地址管理，先梳理优先级。保留可恢复的原配置。独立核对语音转写和各地区语种能否使用。测试线路应有授权和明确的成本控制。

<a id="voices"></a>
## 选择接电话的声音

原配置不用改。要换声音，在 `config.json` 顶层给 `locale` 配一个同地区的 `voice`。这项可省略。不同语言的音色不能混用。

| 地区 | 默认 | 选项二 | 选项三 |
| --- | --- | --- | --- |
| `zh-CN` | `Polly.Zhiyu` | `Polly.Zhiyu-Neural` | `Google.cmn-CN-Wavenet-B` |
| `yue-HK` | `Google.yue-HK-Standard-C` | `Google.yue-HK-Standard-A` | `Google.yue-HK-Standard-B` |
| `en-US` | `Polly.Joanna` | `Polly.Ruth-Neural` | `Google.en-US-Neural2-D` |
| `en-GB` | `Polly.Emma` | `Polly.Emma-Neural` | `Polly.Brian-Neural` |
| `es-MX` | `Polly.Mia` | `Polly.Mia-Neural` | `Polly.Andres-Neural` |

下面两行用于说明字段关系。保留其余配置。接听、外拨提示及按键后的留言都用同一个选项。

```json
{
  "locale": "zh-CN",
  "voice": "Polly.Zhiyu-Neural"
}
```

先核对 [Twilio 语音表](https://www.twilio.com/docs/voice/twiml/say/text-speech) 与实际费用。部分声音另收费。运行 `python3 -IB start.py --check` 只核对选项，没有试听、打电话或验证账户权限。正式接待前，分别听日期、数字、重音与改口。回到不支持声音选择的最初版本时先移除新增的 `voice` 字段，旧版会拒绝不认识的字段。停用时照 [停用与恢复](SECURITY.md) 核对未完成的发送和最新拒联。

For a different voice, set the optional top-level `voice` field for your store's `locale`. Use the matching row above. Omit the field to keep the original default. Check local availability and pricing before switching. The older preview requires removing this optional field before restart.

## 我的 AI

自带模型是可选项。模型关闭时，仍可使用本地问答、收件和跟进。电话服务商继续处理音频、听写与合成。API 的权限和费用请单独确认。比如 [OpenAI 的 API 与聊天订阅分开计费](https://help.openai.com/en/articles/8156019)。

### 1. 在自己的电脑上设置

先停止本店的正式进程。单店且使用默认目录时，Mac 双击 `MyAI.command`，Windows 双击 `MyAI.cmd`。若系统没有显示扩展名，请先核对文件名。也可从终端运行以下命令。

```sh
python3 -IB start.py --my-ai
```

多门店须用命令行，在每条命令末尾加同一个 `--home "本店的私有目录"`。双击入口只处理默认目录。如果没有配置，可选择创建一份空白模板。店名、号码和开关仍要按上文另设。

选择 1，输入单一完整地址与模型标识。核实地址可信、模型属于自己的账户，确认后再按提示输入密钥。输入会隐藏。地址中不能放密钥、查询参数和登录信息。不要在聊天里发密钥。密钥保存在本机的私有配置，必须妥善保护。换地址时要重新输入，程序不会复制旧密钥。

| 接口 | 完整地址示例 | 凭据 |
| --- | --- | --- |
| 本地 Chat Completions | `http://127.0.0.1:11434/v1/chat/completions` | 自己已启动且允许免密的服务可留空 |
| 兼容 Chat Completions | `https://service.example.invalid/v1/chat/completions` | 按提供商说明填写，按 Bearer 发送 |
| Responses | `https://service.example.invalid/v1/responses` | Bearer，由程序请求关闭存储 |
| Messages | `https://service.example.invalid/v1/messages` | 填 API key，按 x-api-key 发送 |

`.invalid` 为无效示例域名，应替换成供应商官方文档中对应项目及地区的完整地址。模型名用本人账户可用的标识。只支持 HTTPS 或本机回环 HTTP。接口格式相符仍可能因为权限、参数、耗时、版本或模型输出不兼容而失效。本机地址可能转接云端，仍需核实。程序不会自动安装模型。

### 2. 明确允许，再单独开通接听

没有启用 `receive_calls` 和通信费用确认时，只会保存，`model.share_text` 保持关闭。开通接听后再运行设置，选择允许或仅保存。允许之前先核对来电告知、同意、供应商所在地、留存和费用。使用文本编辑器也可直接修改同一私有配置里的 `model.name`、`model.url`、`model.key` 与 `model.share_text`。

```sh
python3 -IB start.py --check
```

检查只验证本地配置。若真实通道全部关闭，检查会提示继续练习。网页只显示是否获准和地址类别，无法验证模型已连通。设置不会启动电话、短信、邮件或产生测试流量。正式启用另按上文步骤进行。

### 3. 明确交给模型的内容

本地规则无法处理的部分普通来电才会把最多 360 个字符发往所设接口。程序不会附上来电号码、整本记录或其他账户设置。正文可能自含个人资料，简单筛选无法完全脱敏。模型只能建议营业时间或地址，答案由本地读取店铺资料。模型不能改期、付款、发信或拨号。超时、限流、失败或答案含糊时留作留言，不重试其他账号。模型不可用时通信服务商仍可能收费。

### 4. 停用与回退

先停本店正式进程，再运行设置选 2，确认清空模型配置。旧备份中的密钥不会随之清除，需要时自行到服务商撤销。若要退回只识别 Chat Completions 的版本，先用当前版本关闭并清除新增格式，或在当前私有配置中关闭 `model.share_text`。保留当前数据库和最近的退订，不用旧备份覆盖新消息。核对配置后再启动旧版，两个版本不能同时运行。

## 上线前自己对照

| 测试 | 应看到 |
| --- | --- |
| 先问营业时间，再改口要求预约 | 同一通电话记录能看到要点。店主未核实前不承诺已预约 |
| 同号再发一条短信 | 同一号码能看到来电和短信两条记录。重复投递同一服务商编号不会新增 |
| 外拨收到提示，不按键或按 9 | 不读正文。按 9 后同号禁止再拨。按 1 只是选择收听，不能证明真人身份 |
| 发送 STOP 后试旧草稿 | 不允许提交，重新订阅也要另起草稿和核实同意 |
| 用有权使用的收件人接收一条短信、一封邮件 | 同时查看服务商回执和接收设备。邮件接收不等于进收件箱。结果不明时先查记录 |
| 中途停机再启动 | 已提交但无结果的记录标为待核实，不自动重发。核对服务商的降级线路仍可用 |

停止或回退请看 [SECURITY.md](SECURITY.md)。核对服务商接口时可查 [来电语音](https://www.twilio.com/docs/voice/twiml/gather)、[语音合成](https://www.twilio.com/docs/voice/twiml/say/text-speech)、[外拨状态](https://www.twilio.com/docs/voice/api/call-resource)、[短信状态](https://www.twilio.com/docs/messaging/api/message-resource) 和 [请求签名](https://www.twilio.com/docs/usage/security)。

## English quick setup

Run `python3 -IB start.py --init` to create a private file at `~/.miss-li/desk/config.json`. Edit only that file. Use a separate data folder and account per store. On POSIX, keep the directory at mode 700 and files at 600. Keep all secrets out of source control. Set your store name, public hours and location in the selected language. Review billing and legal requirements before enabling any channel. Use your own independently billed accounts. Never use someone else's parent account as a fallback.

Enable only the channels you need, set `billing_acknowledged` to true after checking the payer, and set a low `daily_attempts` cap for owner-initiated calls, texts and emails. It limits local submissions in UTC, not total cost. Use an authorized SMTP SSL account for mail. Voice and SMS require a Twilio account and an HTTPS origin. Keep the owner port private. Proxy only POST /v1/* to the local webhook port 8061 with the path unchanged. Configure the voice and messaging POST endpoints shown above. Validate with `--check`, then use `--live --open` only after arranging consent and a fallback. Always test with authorized recipients first.
