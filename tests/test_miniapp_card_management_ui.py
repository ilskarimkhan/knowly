"""Mini App card management keeps answers behind an explicit open action."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value=''}
 append(...items){this.children.push(...items)} replaceChildren(...items){this.children=items}}
const all=node=>[node,...node.children.flatMap(all)];
(async()=>{
 const content=new E('main'),status={textContent:''},state={timezone:'UTC'},calls=[];let approved=false,archived=false,deleted=false,shows=0,holdOpen=false,resolveOpen;
 const document={hidden:false,createElement:tag=>new E(tag)},element=(tag,text)=>new E(tag,text);
 const button=(label,fn)=>{const e=element('button',label);e.onclick=fn;return e};
 const base=title=>{const e=element('section',title);content.append(e);return e};
 const action=fn=>fn(),confirm=()=>approved,show=async()=>{shows++};
 const item={id:'card',prompt:'Вопрос',subject:'Математика',topic:'Алгебра',due_at:2000000000,version:1,linked:false,source_unavailable:false};
 const hidden={id:'linked',prompt:'Источник недоступен',subject:'Математика',topic:'Алгебра',due_at:2000000001,version:1,linked:true,source_unavailable:true};
 const call=async(path,body)=>{calls.push({path,body});
  if(path==='/cards/manage')return {items:!deleted&&body.archived===archived?[item,hidden]:[],next_cursor:null};
  if(path==='/card/manage'){const value={id:'card',prompt:'Вопрос',answer:'Секретный ответ',note:'',version:item.version,linked:false};return holdOpen?await new Promise(resolve=>{resolveOpen=()=>resolve(value)}):value}
  if(path==='/card/edit'){item.version++;return {version:item.version}}
  if(path==='/card/archive'){archived=body.archived;item.version++;return {version:item.version}}
  if(path==='/card/delete'){deleted=true;return {deleted:true}}throw Error(path)};
 const api=new Function('content','status','state','document','element','button','base','action','confirm','show','call',
  'let navVersion=0,documentQuestionEpoch=0;'+source+';return {showManagedCards,hide:()=>{document.hidden=true;documentQuestionEpoch++},unhide:()=>{document.hidden=false}}')(
   content,status,state,document,element,button,base,action,confirm,show,call);
 const find=(root,label)=>{const e=all(root).find(n=>n.tag==='button'&&n.textContent===label);assert(e,label);return e};
 await api.showManagedCards();assert.equal(calls.length,1);assert(!all(content).some(n=>n.textContent.includes('Секретный ответ')));
 let card=content.children[1],unavailable=content.children[2];assert(!all(unavailable).some(n=>n.tag==='button'&&n.textContent==='Открыть'));
 holdOpen=true;const pending=find(card,'Открыть').onclick();api.hide();resolveOpen();await pending;
 assert(!all(card).some(n=>n.value==='Секретный ответ'),'hidden view cannot display delayed answer');api.unhide();holdOpen=false;await api.showManagedCards();card=content.children[1];
 await find(card,'Открыть').onclick();assert.equal(calls.at(-1).path,'/card/manage');
 let textareas=all(card).filter(n=>n.tag==='textarea');assert.equal(textareas[1].value,'Секретный ответ');
 textareas[0].value='Новый вопрос';const beforeSave=calls.length;await find(card,'Сохранить').onclick();assert.equal(calls.length,beforeSave,'confirmation required');
 approved=true;await find(card,'Сохранить').onclick();assert.deepEqual(calls.find(c=>c.path==='/card/edit').body,{card_id:'card',expected_version:1,prompt:'Новый вопрос',answer:'Секретный ответ',note:''});
 card=content.children[1];await find(card,'В архив').onclick();assert.equal(archived,true);
 await find(content.children[0],'Архив').onclick();card=content.children[1];await find(card,'Восстановить').onclick();assert.equal(archived,false);
 await find(content.children[0],'Активные карточки').onclick();card=content.children[1];approved=false;await find(card,'Удалить').onclick();assert.equal(deleted,false);
 approved=true;await find(card,'Удалить').onclick();assert.equal(deleted,true);assert.equal(calls.find(c=>c.path==='/card/delete').body.confirm_delete,true);
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniCardManagementUI(unittest.TestCase):
    def test_open_edit_archive_restore_delete(self):
        html = render("synthetic")
        self.assertIn("Управлять карточками", html)
        source = (
            "async function showManagedCards("
            + html.split("async function showManagedCards(", 1)[1].split(
                "\nfunction voiceConsent(", 1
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
