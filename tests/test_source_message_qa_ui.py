import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.checked=false}
 append(...nodes){this.children.push(...nodes)} replaceChildren(...nodes){this.children=nodes}}
const all=n=>[n,...n.children.flatMap(all)];
(async()=>{
 const content=new E('main'),status={textContent:''},calls=[];let approved=false;
 const document={hidden:false,createElement:t=>new E(t),createTextNode:t=>new E('text',t)};
 const element=(tag,text)=>new E(tag,text),button=(text,fn)=>{const e=element('button',text);e.onclick=fn;return e};
 const base=title=>{const e=element('section',title);content.append(e);return e};
 const action=fn=>fn(),confirm=()=>approved,show=async()=>{};
 const call=async(path,body)=>{calls.push({path,body});if(path==='/source-messages')return {channels:['-100','-101'],hidden_low_signal:2,items:[{id:'message',channel_id:'-100',occurred_at:'2030-01-01T12:00:00Z'},{id:'second',channel_id:'-101',occurred_at:'2030-01-01T13:00:00Z'}]};
  if(path==='/source-message')return {text:'<img src=x> Задание сдать завтра',review_token:'a'.repeat(64)};
  if(path==='/source-message/ask')return {status:'answered',findings:[{statement:'Сдать завтра',quote:'Задание сдать завтра',comparison_warnings:['negation_differs']}]};
  if(path==='/source-messages/ask')return {status:'answered',findings:[{statement:'Сдать завтра',quote:'Задание сдать завтра',channel_id:'-101',occurred_at:'2030-01-01T13:00:00Z'}]};throw Error(path)};
 const api=new Function('content','status','document','element','button','base','action','confirm','show','call',
  'let navVersion=0,documentQuestionEpoch=0;'+source+';return {showSourceMessages,hide:()=>{document.hidden=true;documentQuestionEpoch++},unhide:()=>{document.hidden=false}}')(
   content,status,document,element,button,base,action,confirm,show,call);
 await api.showSourceMessages();const card=content.children[1];assert(card);
 const find=(tag,label)=>{const node=all(card).find(e=>e.tag===tag&&(label===undefined||e.textContent===label));assert(node,tag+' '+label);return node};
 const ask=find('button','Задать вопрос'),q=find('textarea'),rights=all(card).find(e=>e.tag==='input');q.value='Когда?';
 await ask.onclick();assert.equal(calls.length,1);
 await find('button','Открыть сообщение').onclick();assert(find('p','<img src=x> Задание сдать завтра'));
 await ask.onclick();assert.equal(calls.length,2,'rights required');rights.checked=true;
 await ask.onclick();assert.equal(calls.length,2,'confirmation required');approved=true;await ask.onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-message/ask',body:{message_id:'message',question:'Когда?',confirms_rights:true,review_token:'a'.repeat(64)}});
 assert(find('blockquote','«Задание сдать завтра»'));assert(all(card).some(n=>n.textContent.includes('числа, их порядок или отрицание в ответе и цитате отличаются')));api.hide();api.unhide();await ask.onclick();assert.equal(calls.length,3,'must reopen after hidden');
 const group=content.children[0],second=content.children[2],groupAsk=all(group).find(n=>n.tag==='button'&&n.textContent==='Спросить по выбранным');
 all(group).find(n=>n.tag==='textarea').value='Что нужно сделать?';await groupAsk.onclick();assert.equal(calls.length,3,'must select reviewed messages');
 await find('button','Открыть сообщение').onclick();await find('button','Добавить в общий вопрос').onclick();
 await all(second).find(n=>n.tag==='button'&&n.textContent==='Открыть сообщение').onclick();await all(second).find(n=>n.tag==='button'&&n.textContent==='Добавить в общий вопрос').onclick();
 await groupAsk.onclick();assert.equal(calls.length,5,'rights required for selected messages');
 all(group).filter(n=>n.tag==='input'&&n.type==='checkbox').at(-1).checked=true;await groupAsk.onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-messages/ask',body:{messages:[{message_id:'message',review_token:'a'.repeat(64)},{message_id:'second',review_token:'a'.repeat(64)}],question:'Что нужно сделать?',confirms_rights:true}});
 assert(all(group).some(n=>n.tag==='blockquote'&&n.textContent==='«Задание сдать завтра»'));
 const search=all(content).find(n=>n.tag==='input'&&n.type==='search');search.value='  алгебра  ';
 await all(content).find(n=>n.tag==='button'&&n.textContent==='Найти').onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-messages',body:{query:'алгебра'}});
 await all(content).find(n=>n.tag==='button'&&n.textContent==='Показать все').onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-messages',body:{}});
 const filters=all(content).filter(n=>n.tag==='select');assert.equal(filters.length,2);filters[0].value='6';filters[1].value='-101';
 await all(content).find(n=>n.tag==='button'&&n.textContent==='Применить фильтры').onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-messages',body:{hours:6,chat_id:'-101'}});
 const newFilters=all(content).filter(n=>n.tag==='select');assert.equal(newFilters[0].value,'6');assert.equal(newFilters[1].value,'-101');
 const noise=all(content.children[0]).find(n=>n.tag==='input'&&n.type==='checkbox');noise.checked=true;
 await all(content).find(n=>n.tag==='button'&&n.textContent==='Применить фильтры').onclick();
 assert.deepEqual(calls.at(-1),{path:'/source-messages',body:{hours:6,chat_id:'-101',hide_low_signal:true}});
 assert(all(content).some(n=>n.textContent==='Скрыто в просмотренной части: 2'));
 await all(content).find(n=>n.tag==='button'&&n.textContent==='Показать все').onclick();assert.deepEqual(calls.at(-1),{path:'/source-messages',body:{}});
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class SourceMessageQuestionUI(unittest.TestCase):
    def test_preview_confirmation_and_hide(self):
        html = render("synthetic")
        self.assertIn("Выбор здесь не отключает фоновую обработку.", html)
        source = (
            "async function showSourceMessages(){"
            + html.split("async function showSourceMessages(){", 1)[1].split(
                "\nasync function showDocument(", 1
            )[0]
        )
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps(source),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
