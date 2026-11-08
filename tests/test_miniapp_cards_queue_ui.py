"""Exercise pagination in the shipped Mini App renderer."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8')).source;
class Node { constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.value=''} append(...x){this.children.push(...x)} replaceChildren(...x){this.children=x} }
const element=(tag,text)=>{const n=new Node(tag);n.textContent=text||'';return n};
const button=(text,fn)=>{const b=element('button',text);b.onclick=fn;return b};
const document={createElement:tag=>new Node(tag)};
const content=new Node('main'),status={textContent:''},calls=[];
const all=n=>[n,...n.children.flatMap(all)], find=(n,text)=>all(n).find(v=>v.tag==='button'&&v.textContent===text);
const state={cards:[{id:'blocked',prompt:'Источник карточки недоступен.',source_unavailable:true,version:1}],cards_next_cursor:{after_due:1,after_id:'cursor'}};
const base=title=>{const n=element('section');n.append(element('h2',title));content.append(n);return n};
const archiveCard=(item,node)=>node.append(button('Убрать из повторения',()=>{calls.push({path:'/card/archive',body:item})}));
const call=async(path,body)=>{calls.push({path,body});if(path==='/cards/page')return {items:[{id:'ok',prompt:'Available question',source_unavailable:false,version:1}],next_cursor:null};if(path==='/card')return {answer:'Available answer',version:1,note:''};throw Error(path)};
const action=async fn=>await fn(),refresh=async()=>{},id=()=> 'request',confirm=()=>true;
let renderer;const show=async()=>{content.replaceChildren();await renderer(1)};
renderer=new Function('document','content','status','state','navVersion','call','element','base','button','action','show','refresh','archiveCard','id','confirm',source+';return showCards;')(document,content,status,state,1,call,element,base,button,action,show,refresh,archiveCard,id,confirm);
(async()=>{
  await show();assert(find(content,'Убрать из повторения'));assert(find(content,'Дальше →'));
  await find(content,'Дальше →').onclick();
  assert(all(content).some(n=>n.textContent==='Available question'));
  assert(!all(content).some(n=>n.textContent==='Available answer'));
  assert.deepEqual(calls.find(x=>x.path==='/cards/page').body,{after_due:1,after_id:'cursor'});
  await find(content,'Показать ответ').onclick();assert(all(content).some(n=>n.textContent==='Ответ: Available answer'));
  await find(content,'← Назад').onclick();assert(find(content,'Убрать из повторения'));
  process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniCardsQueueRenderer(unittest.TestCase):
    def test_unavailable_page_can_navigate_to_available_cards(self):
        html = render("synthetic")
        source = (
            "let cardPage=0,cardCursors=[null];"
            + html.split("let cardPage=0,cardCursors=[null];", 1)[1].split(
                "\nfunction studyConsent", 1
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
