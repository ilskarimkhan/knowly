"""Exercise the Mini App timer and its existing confirmed study-record flow."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element {
  constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.events={};this.value='';this.disabled=false;this.readOnly=false;this.isConnected=true}
  append(...children){this.children.push(...children)}
  replaceChildren(...children){this.children=children}
  addEventListener(name,fn){this.events[name]=fn}
}
const all=n=>[n,...n.children.flatMap(all)];
(async()=>{
 let now=1000,requests=[],recordAttempt=0,sequence=0,clocks=[],refreshes=0,confirmation=true,nextStatus='recorded';
 const document={createElement:tag=>new Element(tag),createTextNode:text=>new Element('text',text)},status={textContent:''},state={timezone:'UTC'};
 const element=(tag,text)=>new Element(tag,text),button=(label,fn)=>{const b=new Element('button',label);b.onclick=fn;return b};
 const action=async fn=>{try{await fn()}catch(e){status.textContent=e.message}},confirm=()=>confirmation;
 const call=async(path,data)=>{requests.push({path,data:{...data}});if(path==='/study/history')return {progress:{studied_minutes:0,remaining_minutes:60},history_available:true,sessions:[],has_more:false,revision:7};if(path==='/study/record'){recordAttempt++;if(recordAttempt===1)throw Error('temporary');return {status:nextStatus,minutes:data.minutes,credited_minutes:data.minutes}}throw Error('unexpected request')};
 const refresh=async()=>{refreshes++},id=()=>`request-${++sequence}`,studyRequests=new Map(),studyTimerCaptures=new Map();
 const FakeDate=class extends Date {static now(){return now}};
 const timer=(fn)=>{clocks.push(fn);return clocks.length},clear=()=>{};
 const api=new Function('document','status','state','element','button','action','confirm','call','refresh','id','studyRequests','studyTimerCaptures','Date','setInterval','clearInterval',
   'let studyTimer=null;'+source+';return {studyPanel,pauseHiddenStudyTimer,getTimer:()=>studyTimer}')(
     document,status,state,element,button,action,confirm,call,refresh,id,studyRequests,studyTimerCaptures,FakeDate,timer,clear);
 async function open(id){const card=new Element('article');await api.studyPanel(card,{id,status:'scheduled'});const details=card.children[0];details.open=true;details.events.toggle();await new Promise(resolve=>setImmediate(resolve));return card}
 function get(root,tag,text){const e=all(root).find(x=>x.tag===tag&&x.textContent===text);assert(e,`missing ${tag} ${text}`);return e}
 const minutes=root=>all(root).find(x=>x.tag==='input'&&x.type==='number');
 const card=await open('task-a');assert.equal(requests.length,1);
 get(card,'button','Начать').onclick();now+=124500;get(card,'button','Пауза').onclick();
 assert.equal(get(card,'div','00:02:04').textContent,'00:02:04');
 get(card,'button','Подставить минуты').onclick();
 assert.equal(minutes(card).value,'2');
 assert.equal(requests.length,1,'timer controls must not save data');
 confirmation=false;await get(card,'button','Записать занятие').onclick();
 assert.equal(requests.length,1,'cancelling confirmation must not save data');confirmation=true;
 await get(card,'button','Записать занятие').onclick();
 assert.equal(recordAttempt,1);assert(api.getTimer(),'failed request must preserve the timer');
 const retry=await open('task-a');assert(minutes(retry).readOnly);
 await get(retry,'button','Записать занятие').onclick();
 const writes=requests.filter(x=>x.path==='/study/record');assert.equal(writes.length,2);
 assert.deepEqual(writes[0].data,writes[1].data);assert.deepEqual(writes[1].data,{task_id:'task-a',minutes:2,expected_revision:7,request_id:'request-1'});
 assert.equal(api.getTimer().elapsed,4500,'unrecorded seconds remain');assert.equal(refreshes,1);
 get(retry,'button','Сбросить').onclick();assert.equal(api.getTimer(),null);
 const a=await open('task-a');get(a,'button','Начать').onclick();const b=await open('task-b');
 assert(get(b,'button','Начать').disabled,'only one task can run a timer');
 get(b,'button','Сбросить').onclick();assert.equal(api.getTimer(),null);
 get(b,'button','Начать').onclick();now+=481*60*1000;clocks.at(-1)();
 assert.equal(api.getTimer().elapsed,480*60*1000);assert.equal(api.getTimer().running,false);
 assert(get(b,'button','Продолжить').disabled);get(b,'button','Подставить минуты').onclick();
 assert.equal(minutes(b).value,'480');
 get(b,'button','Сбросить').onclick();const c=await open('task-c');
 get(c,'button','Начать').onclick();now+=90000;get(c,'button','Пауза').onclick();
 get(c,'button','Подставить минуты').onclick();get(c,'button','Продолжить').onclick();
 now+=10000;get(c,'button','Пауза').onclick();await get(c,'button','Записать занятие').onclick();
 assert.equal(api.getTimer().elapsed,40000,'fractional and newly accumulated time remain');
 get(c,'button','Сбросить').onclick();const d=await open('task-d');
 get(d,'button','Начать').onclick();now+=125000;get(d,'button','Пауза').onclick();get(d,'button','Подставить минуты').onclick();
 minutes(d).value='1';await get(d,'button','Записать занятие').onclick();
 assert.equal(api.getTimer().elapsed,65000,'manual reduction consumes only recorded minutes');
 get(d,'button','Подставить минуты').onclick();nextStatus='voided';await get(d,'button','Записать занятие').onclick();
 assert.equal(api.getTimer().elapsed,65000,'voided replay must not consume timer');nextStatus='recorded';
 get(d,'button','Сбросить').onclick();const e=await open('task-e');
 const pauseOnHide=all(e).find(x=>x.tag==='input'&&x.type==='checkbox');pauseOnHide.checked=true;pauseOnHide.events.change();
 get(e,'button','Начать').onclick();now+=70000;api.pauseHiddenStudyTimer();
 assert.equal(api.getTimer().running,false);assert.equal(api.getTimer().elapsed,70000);
 now+=300000;clocks.at(-1)();assert.equal(api.getTimer().elapsed,70000,'hidden time is excluded');
 get(e,'button','Продолжить').onclick();now+=10000;get(e,'button','Пауза').onclick();assert.equal(api.getTimer().elapsed,80000);
 get(e,'button','Сбросить').onclick();const f=await open('task-f');
 get(f,'button','Начать').onclick();now+=125000;get(f,'button','Пауза').onclick();get(f,'button','Подставить минуты').onclick();
 minutes(f).value='3';await get(f,'button','Записать занятие').onclick();
 assert.equal(api.getTimer().elapsed,5000,'manual increase does not erase fractional timer time');
 get(f,'button','Сбросить').onclick();const g=await open('task-g');
 get(g,'button','Начать').onclick();now+=120000;get(g,'button','Пауза').onclick();get(g,'button','Подставить минуты').onclick();
 get(g,'button','Продолжить').onclick();now+=500*60*1000;await get(g,'button','Записать занятие').onclick();
 assert.equal(api.getTimer().elapsed,478*60*1000,'elapsed time is capped before consuming recorded time');
 get(g,'button','Сбросить').onclick();const h=await open('task-h');
 get(h,'button','Начать').onclick();now+=70000;api.pauseHiddenStudyTimer();
 assert.equal(api.getTimer().running,true,'background timer continues unless pause is selected');
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class StudyTimerUI(unittest.TestCase):
    def test_timer_capture_retry_and_single_active_task(self):
        html = render("synthetic")
        self.assertIn("if(document.hidden){pauseHiddenStudyTimer();", html)
        source = html.split("const STUDY_TIMER_LIMIT=", 1)[1].split("\nasync function show(", 1)[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "const STUDY_TIMER_LIMIT=" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
