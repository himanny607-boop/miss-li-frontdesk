# Miss Li · Self-hosted front desk

A single-store inbox for incoming calls, SMS and follow-up work. The owner can approve one outbound voice message, text or email at a time. [MIT](LICENSE) covers the software. Bring your own Twilio number, SMTP account and optional model endpoint. Your providers charge for usage. The owner interface is in Simplified Chinese.

[Voice choices](SETUP.md#voices) include three published options per locale. Existing defaults are unchanged. Some alternatives cost more. Confirm availability and pricing with your provider before use.

Start with just email or inbound calls. Add a previously blank account later using the same shop name and private directory. Run `python3 -IB start.py --check` first. The offline check compares local shop details without sending a message or saving a new account. Stop the previous instance and back up the entire directory before changing channels. Keep a separate directory, number, HTTPS origin and webhook port for every store.

## Local rehearsal

Use Python 3.11+ with SQLite. No pip packages or platform account are required. In the extracted directory run

```sh
python3 -IB start.py --open
```

On Windows use `py -3 -IB start.py --open`. This opens a loopback-only owner page with a short-lived session secret. Keep the terminal open and keep the URL private. Stop with Ctrl+C. Rehearsal uses fictional input, a separate database and text previews. It cannot send, call or access a model endpoint.

Choose **来电与短信演练** to practice a call or text. Use **试试周二改周三** for a correction on the same call. The owner receives a request for review. The software does not book a slot. Choose **新建联系** to prepare a call, SMS or email. Review the draft, tick both confirmations, then rehearse. On a practice call, try the recipient's side, including keypad choice, reply and voicemail.

## Scope

- Incoming calls announce the business, AI and transcription. The assistant can share owner-approved hours or location and take messages in up to three short turns. Choose one locale per store from Mandarin, Hong Kong Cantonese, US English, UK English or Mexican Spanish.
- A caller using the outbound channel hears a generic prompt first. The recipient can press 1 for a non-sensitive message and optionally leave a transcribed reply, or 9 to stop calls. DTMF does not prove identity. Do not use this feature for confidential or emergency communications.
- Owner-approved SMS and plain-text SMTP-over-TLS email go to one recipient at a time. Carrier delivery and mail submission are recorded separately. This version has no mailbox reader, auto-booking, bulk marketing, call transfer or multi-user access.
- The optional text classifier accepts Chat Completions, Responses or Messages formats. It is off by default. The model can suggest hours or location. It cannot perform actions or write its own spoken answers. Audio and transcription stay with the phone provider.
- The verification suite uses fictional accounts and loopback. Test on your own authorized endpoints before routing real traffic. Results depend on the provider, account approvals, service coverage and local law.

Pausing new calls does not erase an opt-out on a call already placed. Keep a phone or SMS channel and the original webhook URL active while pending calls finish. Email-only mode starts no callback listener. Reconcile missed requests, opt-outs and pending receipts with your provider before resuming contact.

[Deployment guide](SETUP.md#english-quick-setup) · [Data and security](SECURITY.md) · [Chinese guide](README.md)

## When a caller asks you to stop

“Stop calling and text me instead” blocks calls only. A text opt-out blocks texts. An explicit request to stop both blocks both. These requests never grant permission to use another channel. A request to keep a message private is handled separately.

Review time limits, reported speech and ambiguous requests before taking action. These checks use text rules. Transcription errors and mixed languages can lead to mistakes. If a caller withdraws permission to keep speech, check the provider’s retention settings and any copies or backups separately. A phone number does not prove who owns a mailbox.

## Use your own AI

Stop the live desk first. For the default single-store directory, run `MyAI.command` on macOS or `MyAI.cmd` on Windows. For separate stores use `python3 -IB start.py --my-ai --home "DATA"` with that store's private directory. Select 1 to set your endpoint, exact model ID and credential or 2 to clear it. The first run can create an empty template. This operation does not start live traffic or test the provider. Use `--check` before starting the live service. Never put a key in a URL, command argument, screenshot or report.

Only when enabled for real inbound calls, a missed local classification can share up to 360 characters with the one configured endpoint. Caller text can include personal data. Check consent, processing location, retention, costs and account ownership with the provider. A chat subscription may not include API access. A local server may use its own cloud backend. A failure leaves the caller's note with the store. No platform account is used as a backup.

Before rolling back to a release that understands only Chat Completions, clear the model using option 2 if a different protocol is active. Keep the latest local database and opt-outs. See [SETUP.md](SETUP.md).
