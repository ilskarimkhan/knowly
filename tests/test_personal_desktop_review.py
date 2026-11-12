"""Desktop review uses the local index and revalidates an opened snapshot."""

import shutil
import subprocess
import unittest
from pathlib import Path

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[1] / "app/desktop_assets/personal.js"
HARNESS = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; this.className = ''; this.hidden = false; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener() {}
  getContext() { return {clearRect(){}}; }
  querySelectorAll(q) { const cls = q.slice(1); return this.children.flatMap(n => [ ...(n.className === cls ? [n] : []), ...n.querySelectorAll(q) ]); }
}
const elements = new Map(), calls = [], listeners = {}, timers = new Map();
let timerId = 0, exists = true, deferPreview = false, finishPreview, approved = false, guardFull = false, withContext = false, withHints = false;
const document = {hidden:false, getElementById(id) { if (!elements.has(id)) elements.set(id,new Element('div')); return elements.get(id); }, createElement:tag=>new Element(tag), createTextNode:s=>{const n=new Element('text');n.textContent=s;return n;}, addEventListener(name,fn){listeners[name]=fn}};
const window = {addEventListener(name,fn){listeners[name]=fn;}, knowly: {async request(path, options){
  calls.push([path,options]); let status=200, data={};
  if(path.endsWith('/status')) data={state:'ready',monitoring:true};
  else if(path.endsWith('/chats')) data={items:[{id:'123',title:'Тестовый чат'}]};
  else if(path.endsWith('/rules')) data={rules:[{chat_id:'123',topic:'study',direction:'incoming',match_all:false,review_unmatched:true,include:['алгебра'],exclude:[]}],selected_count:1};
  else if(path.endsWith('/events/index')) data={buffer_id:'a'.repeat(32),items:exists?(withHints?[{sequence:7,chat_id:'123',contextual_hint:{priority:'normal',reasons:['reply_to_matching_message']}},{sequence:8,chat_id:'123',contextual_hint:{priority:'low',reasons:['repeated_text']}},{sequence:9,chat_id:'123',truncated:true}]:[{sequence:7,chat_id:'123',topic:'study',match_category:'unmatched',review_hints:['short_reply','repeated_text','unknown']},...(withContext?[{sequence:8,chat_id:'123',reply_to_sequence:7}]:[])]):[],dropped:2,coverage_gap:true,gap_log:{items:[{reason:'connection_lost',detected_at:'2026-11-10T10:00:00+00:00',resumed_at:'2026-11-10T10:10:00+00:00'}],omitted:0}};
  else if(path.endsWith('/events/search')) data={buffer_id:'a'.repeat(32),items:withContext?[{sequence:8,chat_id:'123',reply_to_sequence:7}]:[],dropped:2,coverage_gap:false,gap_log:{items:[],omitted:0}};
  else if(path.endsWith('/events/preview')) {if(deferPreview)await new Promise(resolve=>finishPreview=resolve);if(exists)data={item:{text:'Секретный тестовый текст',truncated:false}};else status=404;}
  else if(path.endsWith('/events/context')) {if(exists)data={item:{text:'Секретный тестовый контекст',truncated:false}};else status=404;}
  else if(path.endsWith('/events/dismiss')) {exists=false;data={removed:true,...(guardFull?{monitoring_paused:true}:{})};}
  else if(path.endsWith('/catch-up')) data={status:'requested',coverage:'unverified',account_wide:true};
  else throw Error('Unexpected request '+path);
  return {ok:status===200,status,async json(){return data;}};
}}};
const context={window,document,confirm:()=>approved,console,setInterval:fn=>{let id=++timerId;timers.set(id,fn);return id;},clearInterval:id=>timers.delete(id)};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);
function find(root,tag,label){if(root.tag===tag&&root.textContent===label)return root;for(const c of root.children){const x=find(c,tag,label);if(x)return x;}return null;}
(async()=>{
  await listeners.knowlyready();
  await document.getElementById('personal-load-chats').onclick();
  const card=document.getElementById('personal-chats').children[0];
  assert.equal(card.rule().review_unmatched,true);
  assert.equal(card.rule().max_age_hours,24);
  document.getElementById('personal-search-query').value=' алгебра ';
  document.getElementById('personal-search-topic').value='study';
  await document.getElementById('personal-search-button').onclick();
  const searchCall=calls.find(([p])=>p.endsWith('/events/search'));
  assert.equal(searchCall[1].method,'POST');
  assert.deepEqual(JSON.parse(searchCall[1].body),{query:'алгебра',topic:'study'});
  assert(find(document.getElementById('personal-events'),'p','Ничего не найдено в текущем буфере.'));
  await document.getElementById('personal-events-button').onclick();
  assert.equal(document.getElementById('personal-search-query').value,'');
  const target=document.getElementById('personal-events');
  assert(find(target,'p','Обнаруженные паузы в этой сессии:'));
  assert(find(target,'p','Время начала — момент обнаружения, не обязательно момент разрыва. Пропущенные сообщения не восстанавливаются.'));
  assert(find(target,'p','study · 123 · без совпадения слов · короткий ответ · похожий текст уже в буфере'));
  assert(find(target,'p','Подсказки основаны на тексте текущего буфера. Повтор или короткий ответ могут быть важными.'));
  const catchUp=find(target,'button','Запросить повторную проверку обновлений');
  await catchUp.onclick(); assert(!calls.some(([p])=>p.endsWith('/catch-up')));
  approved=true; await catchUp.onclick();
  const request=calls.find(([p])=>p.endsWith('/catch-up'));
  assert.deepEqual(JSON.parse(request[1].body),{acknowledges_account_wide:true,acknowledges_unverified:true});
  assert(document.getElementById('personal-status').textContent.includes('полнота не подтверждены'));
  assert(!find(target,'p','Секретный тестовый текст'));
  assert(!calls.some(([p])=>p.endsWith('/events')));
  await find(target,'button','Открыть').onclick();
  assert(find(target,'p','Секретный тестовый текст'));
  assert.equal(timers.size,1);
  exists=false;
  await [...timers.values()][0]();
  assert(!find(target,'p','Секретный тестовый текст'));
  assert.equal(timers.size,0);
  exists=true;
  await find(target,'button','Убрать из буфера').onclick();
  assert(calls.some(([p])=>p.endsWith('/events/dismiss')));
  assert(find(target,'p','Буфер пуст.'));
  assert(document.getElementById('personal-status').textContent.includes('Скрыто до завершения локальной сессии'));
  exists=true; guardFull=true;
  await document.getElementById('personal-events-button').onclick();
  await find(target,'button','Убрать из буфера').onclick();
  assert(document.getElementById('personal-status').textContent.includes('наблюдение остановлено'));
  guardFull=false;
  exists=true;
  await document.getElementById('personal-events-button').onclick();
  await find(target,'button','Открыть').onclick();
  document.hidden=true; listeners.visibilitychange();
  assert.equal(target.children.length,0); assert.equal(timers.size,0);
  document.hidden=false;
  await document.getElementById('personal-events-button').onclick();
  deferPreview=true;
  const pending=find(target,'button','Открыть').onclick();
  assert(finishPreview);
  document.hidden=true; listeners.visibilitychange();
  finishPreview(); await pending;
  assert.equal(target.children.length,0); assert.equal(timers.size,0);
  document.hidden=false; deferPreview=false; withContext=true;
  document.getElementById('personal-search-query').value='ответ';
  await document.getElementById('personal-search-button').onclick();
  const openContext=find(target,'button','Открыть исходное сообщение');
  assert(openContext);
  assert(!find(target,'p','Секретный тестовый контекст'));
  await openContext.onclick();
  const contextCalls=calls.filter(([p])=>p.endsWith('/events/context'));
  assert.deepEqual(JSON.parse(contextCalls.at(-1)[1].body),{buffer_id:'a'.repeat(32),sequence:8,context_sequence:7});
  assert(find(target,'p','Секретный тестовый контекст'));
  exists=false;
  await [...timers.values()][0]();
  assert(!find(target,'p','Секретный тестовый контекст'));
  assert.equal(timers.size,0);
  assert(document.getElementById('personal-status').textContent.includes('Не удалось перепроверить'));
  exists=true;withHints=true;withContext=false;
  await document.getElementById('personal-events-button').onclick();
  const cards=target.children.filter(n=>n.className==='personal-event'),filter=find(target,'select','');
  assert.equal(cards.length,3);assert(filter);
  assert(find(cards[0],'p','Чат · 123 · ответ на сообщение с ключевыми словами'));
  await find(cards[0],'button','Открыть').onclick();assert.equal(timers.size,1);
  const count=calls.length;filter.value='low';filter.onchange();
  assert.deepEqual(cards.map(c=>c.hidden),[true,false,true]);assert.equal(timers.size,0);
  assert(!find(target,'p','Секретный тестовый текст'));assert.equal(calls.length,count);
  filter.value='unknown';filter.onchange();assert.deepEqual(cards.map(c=>c.hidden),[true,true,false]);
  filter.value='all';filter.onchange();assert.deepEqual(cards.map(c=>c.hidden),[false,false,false]);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class PersonalDesktopReview(unittest.TestCase):
    def test_review_opens_one_snapshot_and_revalidates(self):
        result = subprocess.run(
            [NODE, "-e", HARNESS, str(SCRIPT)], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
