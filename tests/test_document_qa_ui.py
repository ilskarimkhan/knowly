import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element{
 constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.isConnected=true;this.open=true;this.events={}}
 append(...nodes){this.children.push(...nodes)}
 replaceChildren(...nodes){this.children=nodes}
 addEventListener(name,fn){this.events[name]=fn}
}
const all=n=>[n,...n.children.flatMap(all)];
(async()=>{
 const root=new Element('main'),status={textContent:''},calls=[];let approved=false;
 const document={hidden:false,createElement:tag=>new Element(tag),createTextNode:text=>new Element('text',text)};
 const element=(tag,text)=>new Element(tag,text),button=(text,fn)=>{const b=element('button',text);b.onclick=fn;return b};
 const base=title=>{const e=element('section',title);root.append(e);return e};
 const action=fn=>fn(),confirm=()=>approved,show=async()=>{},id=()=> 'r';
 const call=async(path,body)=>{calls.push({path,body});if(path==='/documents')return {items:[{id:'doc',name:'Материал',ai_allowed:1}],has_next:false};if(path==='/document/excerpts')return {excerpts:[{text:'<img src=x> цитата'}],coverage:'complete',more_matches:false};if(path==='/document/ask')return {status:'answered',findings:[{statement:'<img src=x>',quote:'Точный фрагмент',comparison_warnings:['numbers_not_in_quote']}],selection_incomplete:true,coverage:'partial',lexical_match:true};throw Error(path)};
 const api=new Function('document','status','content','element','button','base','action','confirm','show','id','call','extractRequests',
  'let navVersion=1,documentPage=0,view="documents",navigationEpoch=0,documentQuestionEpoch=0;'+source+';return {showDocuments}')(
   document,status,root,element,button,base,action,confirm,show,id,call,new Map());
 await api.showDocuments(1);const card=root.children.find(n=>n.textContent==='Материал');assert(card);
 const details=all(card).find(n=>n.tag==='details'),question=all(details).find(n=>n.tag==='textarea');question.value='Объясни';
 const snippets=all(details).find(n=>n.tag==='button'&&n.textContent==='Найти фрагменты без ИИ');await snippets.onclick();assert.equal(calls.at(-1).path,'/document/excerpts');assert(all(details).some(n=>n.textContent==='<img src=x> цитата'));
 const submit=all(details).find(n=>n.tag==='button'&&n.textContent==='Получить ответ');await submit.onclick();assert.equal(calls.length,2);
 approved=true;await submit.onclick();assert.deepEqual(calls.at(-1),{path:'/document/ask',body:{document_id:'doc',question:'Объясни'}});
 assert(all(details).some(n=>n.textContent==='<img src=x>'));assert(all(details).some(n=>n.textContent==='«Точный фрагмент»'));
 assert(all(details).some(n=>n.textContent.includes('смысл ответа автоматически не проверен')));
 assert(all(details).some(n=>n.textContent.includes('числа, их порядок или отрицание в ответе и цитате отличаются')));
 details.open=false;details.events.toggle();assert(!all(details).some(n=>n.textContent==='<img src=x>'));
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class DocumentQuestionUI(unittest.TestCase):
    def test_explicit_question_citations_and_close(self):
        html = render("synthetic")
        source = (
            "async function showDocuments(ticket){"
            + html.split("async function showDocuments(ticket){", 1)[1].split(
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
