"""Exercise the actual Mini App review renderer with a small simulated DOM."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const input=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Node {
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.open=false;this.isConnected=true;this.handlers={}}
  append(...nodes){this.children.push(...nodes)}
  replaceChildren(...nodes){this.children=nodes}
  addEventListener(name,fn){this.handlers[name]=fn}
}
const element=(tag,text,cls)=>{const e=new Node(tag);e.textContent=text||'';e.className=cls||'';return e};
const button=(text,fn,cls)=>{const b=element('button',text,cls);b.onclick=fn;return b};
const all=n=>[n,...n.children.flatMap(all)];
const find=(node,text)=>all(node).find(n=>n.tag==='button'&&n.textContent===text);
let active='resource-a',wrong=['q1'],calls=[],pending=[];
const state={timezone:'Asia/Qyzylorda'},status={textContent:''};
const document={createElement:tag=>new Node(tag)};
const content={title:'Материалы',summary:'Конспект',slides:[],drills:[
  {id:'q1',question:'Вопрос с ошибкой',options:['3','4']},
  {id:'q2',question:'Другой вопрос',options:['A','B']}
]};
const call=async(path,body)=>{
  calls.push({path,body});
  if(path==='/study/pack') return {status:'ready',resource_id:active,stale:false,content,sources:[],review_question_ids:wrong,history:{items:[],has_more:false}};
  if(path==='/study/pack/answer'){wrong=[];return {correct:true,explanation:'Решение'}};
  if(path==='/study/pack/mistake')return {question:'Вопрос с ошибкой',answer:'4',explanation:'Решение',stale:false};
  if(path==='/card/from-mistake')return {id:'card-a',replayed:false};
  throw Error('Unexpected call '+path);
};
const action=fn=>{const p=Promise.resolve().then(fn);pending.push(p);return p};
const run=async()=>{while(pending.length)await Promise.all(pending.splice(0))};
const panel=new Function('document','element','button','status','state','call','action','packRequests','drillRequests','id','confirm','return '+input.source)(document,element,button,status,state,call,action,new Map(),new Map(),()=> 'request-1',()=>true);
(async()=>{
  const card=new Node('section');panel(card,{id:'task',subject:'Алгебра',title:'Сложение'});
  const details=card.children[0];details.open=true;details.handlers.toggle();await run();
  assert(find(card,'Повторить ошибки (1)'));
  await find(card,'Повторить ошибки (1)').onclick();
  assert(all(card).some(n=>n.textContent==='Вопрос с ошибкой'));
  assert(!all(card).some(n=>n.textContent==='Другой вопрос'));
  assert(!all(card).some(n=>n.textContent==='Решение'));
  await find(card,'Создать карточку').onclick();
  assert(all(card).some(n=>n.textContent==='Ответ: 4'));
  await find(card,'Сохранить карточку').onclick();
  const created=calls.find(c=>c.path==='/card/from-mistake');
  assert.equal(created.body.question_id,'q1');assert.equal(created.body.confirm_creation,true);
  assert.equal(created.body.subject,'Алгебра');assert.equal(created.body.topic,'Сложение');
  await find(card,'4').onclick();
  const answer=calls.find(c=>c.path==='/study/pack/answer');
  assert.equal(answer.body.question_id,'q1');assert.equal(answer.body.expected_resource,'resource-a');
  assert(all(card).some(n=>n.textContent==='Верно. Решение'));
  await find(card,'Обновить список').onclick();
  assert(all(card).some(n=>n.textContent.includes('последним неверным ответом сейчас нет')));
  await find(card,'К материалам').onclick();
  active='resource-b';
  await find(card,'Повторить ошибки (0)').onclick();
  assert(status.textContent.includes('набор изменился'));
  assert(find(card,'Повторить ошибки (0)'));
  process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class StudyReviewRenderer(unittest.TestCase):
    def test_review_only_wrong_answers_and_refresh_after_correction(self):
        html = render("synthetic")
        source = (
            "function studyPackPanel(card,item){"
            + html.split("function studyPackPanel(card,item){", 1)[1].split(
                "\nasync function studyPanel", 1
            )[0]
        )
        completed = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": source}, ensure_ascii=False),
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "ok")
