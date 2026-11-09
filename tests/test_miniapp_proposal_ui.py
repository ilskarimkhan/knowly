"""Exercise the shipped proposal renderer with a small simulated DOM."""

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
  constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value='';this.checked=false;}
  append(...nodes){this.children.push(...nodes)}
}
function element(tag,text,cls){const e=new Node(tag);e.textContent=text||'';e.className=cls||'';return e}
const document={createElement:tag=>new Node(tag),createTextNode:text=>element('text',text)};
function all(root){return [root,...root.children.flatMap(all)]}
function fixture(action,issues,status='scheduled'){
  return {items:[{proposal_id:'id',version:2,actions:[action],action_states:['pending'],
    issues:[issues],action_targets:[{id:'task',title:'Старое название',subject:'Математика',minutes:30,remaining_minutes:30,deadline:'2030-01-10T10:00:00Z',status,not_before:null}],
    corrected_fields:{},duplicate_suggestions:[],review_tokens:['a'.repeat(64)]}]};
}
async function run(data){
  const content=new Node('main'),status={textContent:''},state={timezone:'Asia/Qyzylorda'},calls=[];
  const base=title=>{const c=element('section');c.append(element('h2',title));content.append(c);return c};
  const button=(text,fn,cls)=>{const b=element('button',text,cls);b.onclick=fn;return b};
  const call=async(path,body)=>{calls.push({path,body});return path==='/proposals'?data:{}};
  const action=async fn=>await fn(),show=async()=>{},refresh=async()=>{},confirm=()=>true;
  const showProposals=new Function('document','content','status','state','navVersion','call','element','base','button','action','show','refresh','confirm','return '+input.source)(document,content,status,state,1,call,element,base,button,action,show,refresh,confirm);
  await showProposals(1);return {content,calls,status};
}
(async()=>{
  const a={tool:'update_task',task:null,deadline:null,duration_minutes:null,evidence:'Срок перенесён'};
  const review=await run(fixture(a,['deadline'],'needs_review'));
  let nodes=all(review.content);
  assert(nodes.some(n=>n.textContent.includes('Изменить задание')));
  assert(nodes.some(n=>n.textContent.includes('Нужно уточнить: срок')));
  assert(!nodes.some(n=>n.tag==='button'&&n.textContent==='Подтвердить'));
  const label=nodes.find(n=>n.tag==='label'&&n.textContent==='Новый срок с часовым поясом');
  assert(label);label.children.find(n=>n.tag==='input').value='2031-01-02T10:00:00Z';
  await nodes.find(n=>n.tag==='button'&&n.textContent==='Сохранить уточнение').onclick();
  const edit=review.calls.find(c=>c.path==='/proposal/edit');
  assert.equal(edit.body.deadline,'2031-01-02T10:00:00Z');
  assert.equal(edit.body.expected_version,2);
  const ready=await run(fixture({...a,task:{title:'Новое название'},duration_minutes:40,deadline:'2031-01-02T10:00:00Z'},[],'needs_review'));
  nodes=all(ready.content);
  assert(nodes.some(n=>n.textContent==='Новое название: Новое название'));
  assert(nodes.some(n=>n.textContent==='Новая длительность: 40 мин'));
  assert(nodes.some(n=>n.textContent.startsWith('Новый срок: ')));
  await nodes.find(n=>n.tag==='button'&&n.textContent==='Подтвердить').onclick();
  const apply=ready.calls.find(c=>c.path==='/proposal/apply');
  assert.equal(apply.body.review_token,'a'.repeat(64));assert.deepEqual(apply.body.indices,[0]);
  const ambiguous=await run(fixture({tool:'cancel_task',task:null,evidence:'Отмена?'},['title']));
  nodes=all(ambiguous.content);
  assert(nodes.some(n=>n.textContent.includes('Отмена требует уточнения')));
  assert(!nodes.some(n=>n.tag==='button'&&n.textContent==='Подтвердить'));
  const dup=fixture({tool:'create_task',task:{title:'Алгебра',deadline:'2030-01-10T10:00:00Z',duration_minutes:30}},[]);
  dup.items[0].duplicate_suggestions=[{action_index:0,task_id:null,proposal_action_index:1,title:'Алгебра',deadline:'2030-01-10T10:00:00Z',status:'pending'}];
  const similar=await run(dup);nodes=all(similar.content);
  assert(nodes.some(n=>n.textContent.includes('Предложение 2: Алгебра')));
  await nodes.find(n=>n.tag==='button'&&n.textContent==='Создать как новую').onclick();
  assert.equal(similar.calls.find(c=>c.path==='/proposal/apply').body.acknowledge_duplicates,true);
  process.stdout.write('ok');
})().catch(error=>{process.stderr.write(String(error.stack||error));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class ProposalRenderer(unittest.TestCase):
    def test_teacher_changes_are_visible_and_uncertainty_blocks_apply(self):
        html = render("synthetic")
        source = html.split("async function showProposals(ticket){", 1)[1].split(
            "\nfunction studyConsent", 1
        )[0]
        source = "async function showProposals(ticket){" + source
        completed = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": source}, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "ok")
