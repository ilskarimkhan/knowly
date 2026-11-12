"""Selected text is prepared locally and sent only after explicit confirmation."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const {source}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class Element{
 constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.checked=false;this.files=[]}
 append(...nodes){this.children.push(...nodes)}
}
const all=n=>[n,...n.children.flatMap(all)];
(async()=>{
 const root=new Element('main'),status={textContent:''},sent=[],calls=[];let approved=false,shows=0;
 const document={createElement:tag=>new Element(tag),createTextNode:text=>new Element('text',text)};
 const element=(tag,text)=>new Element(tag,text),button=(text,fn)=>{const b=element('button',text);b.onclick=fn;return b};
 const base=title=>{const e=element('section',title);root.append(e);return e};
 const action=fn=>fn(),confirm=()=>approved,show=async()=>{shows++},id=()=> 'request-1';
 const call=async(path,body)=>{calls.push({path,body});if(path==='/documents')return {items:[],has_next:false};if(path==='/document/extract')return {proposal_id:'proposal'};throw Error(path)};
 class File {constructor(parts,name,options){this.contents=parts.join('');this.name=name;this.type=options.type}}
 class FormData {constructor(){this.values={}} append(k,v){this.values[k]=v}}
 const fetch=async(path,options)=>{sent.push({path,options});return {ok:true,json:async()=>({id:'doc-1'})}};
 const tg={initData:'synthetic'},location={pathname:'/mini/source'},extractRequests=new Map();
 const api=new Function('document','status','content','element','button','base','action','confirm','show','id','call','File','FormData','fetch','tg','location','extractRequests',
  'let navVersion=1,documentPage=0,view="documents",navigationEpoch=0;'+source+';return {showDocuments,redactPastedContacts,redactPastedLinks,getView:()=>view}')(
   document,status,root,element,button,base,action,confirm,show,id,call,File,FormData,fetch,tg,location,extractRequests);
 await api.showDocuments(1);const paste=root.children.find(n=>n.textContent==='Найти задания в тексте');assert(paste);
 const find=(tag,text)=>{const n=all(paste).find(x=>x.tag===tag&&(text===undefined||x.textContent===text));assert(n,`missing ${tag} ${text}`);return n};
 const input=find('textarea'),rights=all(paste).find(n=>n.tag==='input'&&n.type==='checkbox');assert(rights);
 input.value='Задача до 2031-01-10 18:00. Анна: +7 (777) 123-45-67; anna@example.com; https://example.com/private?token=abc.';
 find('button','Скрыть контакты').onclick();
 assert(input.value.includes('2031-01-10 18:00'));assert(!input.value.includes('777) 123'));
 assert(!input.value.includes('anna@example.com'));assert(input.value.includes('Анна'));
 assert(status.textContent.includes('адресов: 1')&&status.textContent.includes('номеров: 1'));
 find('button','Скрыть ссылки').onclick();assert(!input.value.includes('https://example.com'));
 assert(input.value.includes('[ссылка скрыта].'));
 assert(all(paste).some(n=>n.textContent.includes('имена и другие сведения могут остаться')));
 const submit=find('button','Передать агенту');await submit.onclick();assert.equal(sent.length,0);
 rights.checked=true;await submit.onclick();assert.equal(sent.length,0,'confirmation is required');
 const saveOnly=find('button','Сохранить без ИИ');await saveOnly.onclick();assert.equal(sent.length,0);
 approved=true;const finalText=input.value;await saveOnly.onclick();assert.equal(sent.length,1);
 assert(!calls.some(x=>x.path==='/document/extract'),'saving alone must not invoke the agent');
 assert(status.textContent.includes('ИИ для этого действия не вызывался'));
 assert.equal(sent[0].options.body.values.file.contents,finalText);assert.equal(input.value,'');
 input.value=finalText;rights.checked=true;await submit.onclick();assert.equal(sent.length,2);
 const fields=sent[1].options.body.values;assert.equal(fields.file.contents,finalText);
 assert.equal(fields.index_document,'false');assert(!fields.file.contents.includes('anna@example.com'));
 assert(!fields.file.contents.includes('https://example.com'));assert.equal(input.value,'');
 assert.deepEqual(calls.at(-1),{path:'/document/extract',body:{document_id:'doc-1',request_id:'request-1'}});
 assert.equal(api.getView(),'proposals');assert.equal(shows,2);
 const date=api.redactPastedContacts('Срок 10-11-2030 18:00; 45 минут');assert.equal(date.phones,0);
 const short=api.redactPastedContacts('Задачи 12345678 и телефон +7 777 123 45 67');assert.equal(short.phones,1);
 assert(short.text.includes('12345678'));assert(short.text.includes('[номер скрыт]'));
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class SelectedTextPrivacyUI(unittest.TestCase):
    def test_local_redaction_and_explicit_transfer(self):
        html = render("synthetic")
        source = html.split("function redactPastedContacts(text){", 1)[1].split(
            "\nasync function showDocument(", 1
        )[0]
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps({"source": "function redactPastedContacts(text){" + source}),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
