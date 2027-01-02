'use strict';
// UI and webhook traffic are served on different listeners. The local session key never goes to disk.
const $=id=>document.getElementById(id);
let key=location.hash.slice(1);
if(key) {
  history.replaceState(null,'','/');
  try { sessionStorage.setItem('desk.key',key); } catch {}
} else {
  try {key=sessionStorage.getItem('desk.key')||'';}catch{}
}
const panel=$('panel'), list=$('list');
let current=null, record='', scope=null, page=0, due=false, seq=0, edit=false, busy=false;
const channel={sms:'短信',voice:'电话',email:'邮件'};
const route={sms:'send_sms',voice:'place_calls',email:'send_mail'};
const label={
  started:'来电已到',received:'已收件',missed:'未听清',draft:'草稿',submitting:'提交中',
  unknown:'结果待查',queued:'服务商已排队',initiated:'已发起',ringing:'响铃中','in-progress':'线路接通',
  answered:'线路接通',completed:'线路已结束',busy:'占线',failed:'失败','no-answer':'无人接听',
  canceled:'已取消',accepted:'服务商已接收',sending:'正在发送',sent:'服务商已发出',
  delivered:'服务商报送达',undelivered:'未送达',review:'回执待查',rehearsed:'本机演练'
};
const types={note:'留言',appointment:'预约待核',concern:'售后',preference:'联系偏好',message:'主动联系',
  missed:'未听清',protected:'私密消息',info:'店铺问答'};
const el=(tag,txt,cls='')=>{let node=document.createElement(tag);node.className=cls;if(txt!==undefined)node.textContent=txt;return node;};
const p=(txt,cls)=>el('p',txt,cls);
const timeOf=t=>new Intl.DateTimeFormat('zh-CN',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(t*1000));
const uid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
function icon(k){
  const paths={
    voice:'M5 3h4l2 5-3 2q1 4 6 6l2-3 5 2v4q-1 3-6 1Q5 17 3 7q0-4 2-4Z',
    sms:'M4 4h16q2 0 2 3v8q0 3-3 3H9l-5 3v-3q-2 0-2-3V7q0-3 2-3ZM7 9h10M7 13h6',
    email:'M3 5h18v14H3ZM3 5l9 8 9-8'};
  let box=el('span',undefined,'icon '+k),svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');
  svg.setAttribute('viewBox','0 0 24 24');path.setAttribute('d',paths[k]);svg.append(path);box.setAttribute('aria-hidden','true');box.append(svg);return box;
}
function say(txt='',error=false){$('status').textContent=txt;$('status').classList.toggle('error',error);}
async function api(op,body={}){
  if(!key)throw Error('请从本机启动窗口中的私有入口打开本页。');
  let res;
  try{
    res=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+key},cache:'no-store',body:JSON.stringify(body)});
  }catch{throw Error('连接中断。请先刷新记录核对结果，别重复发送。');}
  let result;
  try{result=await res.json();}catch{throw Error('没有收到完整结果，请先核对记录。');}
  if(!res.ok)throw Error(result.error||'操作未完成，请刷新');
  return result;
}
function button(text,action,cls=''){
  const b=el('button',text,cls);
  b.type='button';b.onclick=()=>{if(!busy)action()};return b;
}
function group(...buttons){const area=el('div',undefined,'buttons');area.append(...buttons);return area;}
function openPanel(editing=false){
  edit=editing;
  document.body.classList.add('panel-open');
  if(matchMedia('(max-width:760px)').matches){
    window.scrollTo(0,0);$('right').focus({preventScroll:true});
  }
}
function back(){edit=false;document.body.classList.remove('panel-open');}
async function change(op,body,msg){
  if(busy)return;
  busy=true;say();
  try {
    const r=await api(op,body);
    if(op==='practice'||op==='draft') {scope=null;page=0;due=false;}
    if(r.id)record=r.id;
    if(op==='practice'&&!r.id)record='';
    edit=false;
    const replied=r.answer||(op==='confirm'?(current.live?label[r.status]||'待核对':'仅完成演练，没有拨号或发送'):msg);
    await refresh(false);
    say(replied);
    if(['draft','confirm','practice'].includes(op))openPanel(false);
  } catch(e){
    say(e.message,true);
    if(op==='confirm'){
      // Keep an uncertain send locked until the owner explicitly reloads.
      panel.replaceChildren(el('h2','先核对发送记录'),p('不要再次提交同一条消息。'+e.message,'notice'),
        button('刷新核对',()=>{edit=false;refresh();},'primary'));
      edit=true;
    }
  } finally {busy=false;}
}
function blank(){
  const b=el('div',undefined,'blank');
  b.append(icon('sms'),el('strong',scope?'暂时没有更多记录':due?'现在没有到期事项':'这里会收到第一条消息'),
    p(current.live?'来电和短信将在接入后自动归档。':'本机练习使用虚构资料，不联系任何人。'));
  return b;
}
function entry(x){
  const b=button('',()=>{record=x.id;renderList();detail(x);openPanel();},'entry');
  const row=el('div',undefined,'row'),info=el('div'),line=el('div',undefined,'between');
  line.append(el('b',(x.direction==='in'?'收到':x.status==='draft'?'草拟':x.status==='rehearsed'?'演练':'主动联系 · ')+channel[x.channel]+' · '+(types[x.category]||x.category)),el('time',timeOf(x.modified)));
  const meta=el('div',undefined,'between');
  const chip=el('span',x.closed?'已归档':x.next_at>current.now?'到时跟进':label[x.status]||'待核对',
    'chip'+(['unknown','failed','review','missed','undelivered'].includes(x.status)?' warn':''));
  meta.append(el('small',x.address||'未显示号码'),chip);
  info.append(line,p(x.subject||x.body||'暂无文字，先确认接听情况','ellipsis'),meta);
  row.append(icon(x.channel),info);b.append(row);
  b.setAttribute('aria-current',String(record===x.id));return b;
}
function renderList(){
  $('all').setAttribute('aria-pressed',String(!due));$('due').setAttribute('aria-pressed',String(due));
  $('filter').hidden=!scope;
  list.replaceChildren(...current.rows.map(entry));
  if(!current.rows.length)list.append(blank());
  $('pager').hidden=!page&&!current.more;$('prev').disabled=page===0;$('next').disabled=!current.more;
  $('page').textContent='第 '+(1+page)+' 页';
}
function overview(){
  panel.replaceChildren(el('span',current.live?'本店的通信记录':'不需要账号','label'),el('h2',current.live?'从一条待办开始':'用一通来电试试'));
  if(!current.live){
    panel.append(p('模拟一位客人打来电话问营业时间。接着让他发短信改预约，看看前台留下了什么。'),
       p('用虚构资料就好。练习数据单独保存，不会变成真实客户或真实预约。','note'),
       button('模拟一通来电',()=>practice('voice'),'primary'));
  }else{
    panel.append(p('选择左侧记录查看原文和跟进事项。发送前请逐条核实对方、许可和费用。'),
      p('已启用通道 · '+current.enable.map(k=>({receive_calls:'来电',receive_sms:'收短信',place_calls:'拨电话',send_sms:'发短信',send_mail:'发邮件'}[k])).join(' / '),'note'),
      p('通道已配置不代表实际接通。请检查服务商收据。'));
  }
}
function render(){
  document.body.classList.toggle('live',current.live);
  $('mode').textContent=current.live?'正式 · 可能计费':'本机练习 · 零外发';
  $('shop').textContent=current.shop+'  /  通信台';
  $('title').textContent=current.due?'有 '+current.due+' 件事等您跟进':current.total?'暂无到期待办':'欢迎来到通信前台';
  $('summary').textContent='共 '+current.total+' 条记录，'+current.open+' 条未归档。'+
     (current.live?'今天主动联系已用 '+current.used+' / '+current.daily+' 次（UTC）。':'演练不访问通信服务或模型。');
  const modelStatus={
    practice:['本机练习','练习不读取正式配置，不调用模型。'],
    off:['未开启','营业时间、地址和留言仍由本机处理。'],
    loopback:['自带 · 本机地址','已允许使用指定的本机接口。请确认本机服务是否另行联网。本页不验证服务状态。'],
    https:['自带 · HTTPS 地址','已允许使用自己的接口。账号是否有效、由谁计费，需到供应商处核对。']
  };
  const info=Object.hasOwn(modelStatus,current.personal_ai)?modelStatus[current.personal_ai]:['未核实','请先检查本店配置。'];
  $('ai-state').textContent=info[0];
  $('ai-usage').textContent=info[1]+' 模型出错时留作留言，不会换用平台账户。';
  $('practice').hidden=current.live;
  $('compose').hidden=!Object.values(route).some(k=>current.enable.includes(k));
  $('privacy').textContent=current.live?'单店本机保存 · 此页面及地址仅供店主使用 · 不发送自动营销信息。':'所有练习只写在本机。正式启用须自备账号、配置和授权。';
  $('main').hidden=false;
  const selected=current.rows.find(x=>x.id===record);
  if(!edit&&!selected)record=current.rows[0]?.id||'';
  renderList();
  if(!edit){
    const x=current.rows.find(r=>r.id===record);
    if(x)detail(x);else overview();
  }
}
async function refresh(clear=true,background=false){
  const n=++seq;
  if(clear)say();
  try {
    let snap=await api('snapshot',{include_ai:true,offset:page*60,address:scope,waiting:due});
    if(n!==seq)return;
    if(background&&edit)return;
    if(background&&current&&JSON.stringify(snap.rows)===JSON.stringify(current.rows)&&snap.due===current.due&&snap.total===current.total)return;
    current=snap;render();
  }catch(e){
    if(n===seq)say(e.message,true);
    if(!clear&&!background)throw e;
  }
}
function go(filter,contact=null,offset=0){
  if(busy)return;
  back();due=filter;scope=contact;page=offset;record='';refresh();
}
function field(id,caption,value='',area=false,limit=160){
  const l=el('label',caption);l.htmlFor=id;
  const i=el(area?'textarea':'input');i.id=id;i.maxLength=limit;i.value=value;i.autocomplete='off';
  panel.append(l,i);return i;
}
function tick(caption){
  const l=el('label',undefined,'check'),i=el('input');i.type='checkbox';
  l.append(i,el('span',caption));panel.append(l);return i;
}
function detail(x){
  let heading=el('div',undefined,'between');
  heading.append(el('span',(x.direction==='in'?'收到':'准备联系')+' · '+channel[x.channel],'label'),
    el('span',label[x.status]||x.status,'chip'));
  panel.replaceChildren(heading);
  panel.append(el('h2',x.subject||types[x.category]||'详情'),p((x.address||'未显示号码')+' · '+timeOf(x.created)));
  const own=x.direction==='out';
  if(x.no_contact||x.no_sms||x.no_voice){
    panel.append(p(x.no_contact?'已停止联系，不能再从前台联系这个地址。':
      [x.no_sms?'已停短信':'',x.no_voice?'已拒接电话':''].filter(Boolean).join(' · ')+'。请勿擅自换渠道联系。','notice'));
  }
  if(x.body)panel.append(p(x.body,'content'));
  if(x.choice){
    const summary={listen:'收到了按键 1，已返回留言。身份、是否听完仍待核对。',stop:'对方按 9 停止来电，偏好已更新。',skip:'未收到有效收听选择，未播放正文。'};
    panel.append(p(summary[x.choice],'notice'));
    if(x.reply)panel.append(el('h3','对方回复 · '+(types[x.reply_kind]||'待核实')),p(x.reply,'content'));
  }
  if(own&&!current.live&&!x.closed&&x.channel==='voice'&&x.status==='rehearsed'){
    if(!x.choice){
      panel.append(p('换到接电话的一方试试。现在只能听到店名和按键提示。'));
      const pick=digit=>change('practice',{kind:'pickup',id:x.id,digit});
      panel.append(group(button('按 1 收听',()=>pick('1'),'primary'),button('模拟信箱',()=>pick('')),button('按 9 停止来电',()=>pick('9'))));
    }else if(x.choice==='listen'&&!x.reply_kind){
      const reply=field('replyText','对方说','想改到周五，我还要再确认一下。',true,360);
      reply.oninput=()=>{edit=true;};
      panel.append(button('模拟对方回复',()=>change('practice',{kind:'reply',id:x.id,text:reply.value}),'primary'));
    }
  }
  if(x.closed)panel.append(p('已归档，通信结果仍以服务商回执为准。','note'));
  else panel.append(p((x.next_at>current.now?'下次查看 · '+timeOf(x.next_at)+'。':'')+x.step,'note'));
  if(x.note)panel.append(p('店内备注 · '+x.note));
  const review=(action,extra={})=>change('review',{id:x.id,revision:x.revision,action,...extra},'已更新本店记录');
  if(own&&!x.closed&&x.status==='draft'){
    const barred=x.no_contact||(x.channel==='sms'&&x.no_sms)||(x.channel==='voice'&&x.no_voice);
    if(current.live){
      panel.append(p('正式操作会产生费用。'+(x.channel==='voice'?'接听方可能是语音信箱。请不要发送任何敏感内容。':'服务商收下不代表对方已读。'),'notice'));
    }
    if(!barred){
      const c1=tick(current.live?'我已确认对方同意本次联系，内容无敏感信息。':'练习确认 · 已核对虚构收件人和内容');
      const c2=tick(current.live?'确认本次操作和可能的费用。':'练习确认 · 不产生任何真实通信');
      let send=button(current.live?(x.channel==='voice'?'拨打这通电话':x.channel==='sms'?'发送这条短信':'发送这封邮件'):'完成本机演练',()=>{
        send.disabled=true;edit=true;
        change('confirm',{id:x.id,revision:x.revision,address:x.address,consent:c1.checked,confirmed:c2.checked,live:current.live});
      },'primary block');
      send.disabled=true;
      c1.onchange=c2.onchange=()=>{edit=true;send.disabled=!(c1.checked&&c2.checked);};
      panel.append(send);
    }
    panel.append(group(button('撤销草稿',()=>review('close'))));return;
  }
  let buttons=[];
  if(x.address)buttons.push(button('这个地址的记录',()=>go(false,x.address)));
  if(!x.closed){
    buttons.push(button('1 小时后跟进',()=>review('snooze',{after:3600})),button('24 小时后跟进',()=>review('snooze',{after:86400})),
      button('记进展',()=>{edit=true;let note=field('note','店内备注',x.note,true,360);
        panel.append(group(button('保存备注',()=>review('note',{note:note.value}),'primary'),button('取消',()=>{edit=false;detail(x);})));note.focus();}),
      button('归档',()=>review('close')));
    if(x.address&&!x.no_contact)buttons.push(button('禁止联系',()=>{
      if(confirm('确认禁止从本店联系这个地址？此操作不会发消息。'))review('block');
    },'danger'));
    if(!own&&x.address&&!x.no_contact&&!x.no_sms&&!x.no_voice&&addressPermitted(x)){
      buttons.unshift(button('起草回复',()=>compose(x.channel,x.address),'primary'));
    }
  }else if(x.status!=='canceled')buttons.push(button('重新跟进',()=>review('reopen')));
  panel.append(group(...buttons));
}
function addressPermitted(x){return current.enable.includes(route[x.channel]);}
function compose(kind,address=''){
  openPanel(true);say();
  const keys=Object.keys(route).filter(k=>current.enable.includes(route[k]));
  if(!keys.includes(kind))kind=keys[0];
  if(!kind)return;
  panel.replaceChildren(el('h2','新建联系'),p('先存草稿，再由您核对和确认。'));
  const bar=el('div',undefined,'channels');panel.append(bar);
  for(const k of keys){
    let b=button(channel[k],()=>{if(k!==kind)compose(k);});
    b.setAttribute('aria-pressed',String(k===kind));bar.append(b);
  }
  let to=field('address',kind==='email'?'收件邮箱':'对方号码（含国家区号）',address||(!current.live?(kind==='email'?'demo@example.invalid':'+12025550142'):''),false,254);
  let sub=kind==='email'?field('subject','主题'):null;
  let body=field('body',kind==='voice'?'要代为转达的话':'正文','',true,{sms:800,voice:320,email:12000}[kind]);
  if(kind==='voice')panel.append(p('接通后先说明店名和 AI 身份。按 1 收听并可留言，按 9 拒绝来电。按键不能证明身份，切勿发送任何敏感内容。','notice'));
  const id=uid();
  panel.append(group(button('核对草稿',()=>change('draft',{id,channel:kind,address:to.value.trim(),body:body.value,subject:sub?.value||''},'草稿已保存，尚未发送'),'primary'),button('取消',cancel)));
}
function cancel(){back();say();render();}
function practice(kind='voice'){
  if(current.live)return;
  openPanel(true);say();
  panel.replaceChildren(el('h2','来电与短信演练'),p('用同一位虚构客人的号码。不会拨号，也不会发出短信。'));
  let bar=el('div',undefined,'channels');panel.append(bar);
  for(let k of ['voice','sms']){
    let b=button(k==='voice'?'模拟来电':'模拟短信',()=>practice(k));
    b.setAttribute('aria-pressed',String(k===kind));bar.append(b);
  }
  let text=field('practiceText',kind==='voice'?'客人说':'客人发来',kind==='voice'?'请问你们几点开门？':'周五那单，想改到下午三点。',true,360);
  const id=uid();
  const actions=[button('运行一次',()=>change('practice',{kind,text:text.value,id}),'primary')];
  if(kind==='voice')actions.push(button('试试周二改周三',()=>change('practice',{
    kind,id,text:'我想预约周二上午。',correction:'说错了，我想约周三下午三点。'
  })));
  actions.push(button('取消',cancel));
  panel.append(group(...actions));
}
$('compose').onclick=()=>{if(!busy)compose();};
$('practice').onclick=()=>{if(!busy)practice();};
$('back').onclick=cancel;
$('clear').onclick=$('all').onclick=()=>go(false);
$('due').onclick=()=>go(true);
$('prev').onclick=()=>go(due,scope,page-1);
$('next').onclick=()=>go(due,scope,page+1);
$('refresh').onclick=()=>{if(!busy){edit=false;refresh();}};
refresh();
setInterval(()=>{if(!document.hidden&&!busy&&!edit&&current)refresh(false,true);},15000);
