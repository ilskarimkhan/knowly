"""Exercise the YouTube lookup and consent UI without Telegram or a real provider."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")
HARNESS = r"""
const assert=require('node:assert/strict');
const source=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
class E{constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.disabled=false}
 append(...items){this.children.push(...items)} replaceChildren(...items){this.children=items}}
const all=node=>[node,...node.children.flatMap(all)];
(async()=>{
 const content=new E('main'),status={textContent:''},calls=[];let approved=false,hold=false,resolveRequest,shows=0;
 const document={hidden:false,createElement:tag=>new E(tag),createTextNode:text=>new E('#text',text)},element=(tag,text)=>new E(tag,text);
 const base=title=>{const e=element('section',title);content.append(e);return e};
 const button=(label,fn)=>{const e=element('button',label);e.onclick=fn;return e};
 const action=fn=>fn(),confirm=()=>approved,show=async()=>{shows++};
 const call=async(path,body)=>{calls.push({path,body});if(path==='/settings/youtube-metadata-consent')return {enabled:body.enabled};
  const result={title:'<b>Без HTML</b>',channel:'Школа',published_at:'2026-01-02T12:00:00Z',duration_iso8601:'PT3M5S',caption_available:true,video_id:'abcDEF_1234'};
  return hold?await new Promise(resolve=>{resolveRequest=()=>resolve(result)}):result};
 const api=new Function('content','status','document','element','base','button','action','confirm','show','call',
  'let navVersion=1,documentQuestionEpoch=0;'+source+';return {youtubeMetadataCard,youtubeMetadataConsent,hide:()=>{document.hidden=true;documentQuestionEpoch++},unhide:()=>{document.hidden=false}}')(
   content,status,document,element,base,button,action,confirm,show,call);
 const find=(root,label)=>{const node=all(root).find(n=>n.tag==='button'&&n.textContent===label);assert(node,label);return node};
 api.youtubeMetadataCard(1);const card=content.children[0],input=all(card).find(n=>n.tag==='input');
 input.value='https://youtu.be/abcDEF_1234';await find(card,'Получить сведения').onclick();assert.equal(calls.length,0);
 approved=true;hold=true;const pending=find(card,'Получить сведения').onclick();api.hide();resolveRequest();await pending;
 assert(!all(card).some(n=>n.textContent==='<b>Без HTML</b>'));api.unhide();hold=false;
 await find(card,'Получить сведения').onclick();assert.deepEqual(calls.at(-1).body,{url:input.value,confirms_request:true});
 assert(all(card).some(n=>n.tag==='h3'&&n.textContent==='<b>Без HTML</b>'));assert(all(card).some(n=>n.textContent==='Длительность: 3 мин 5 с'));
 const link=all(card).find(n=>n.tag==='a');assert.equal(link.href,'https://www.youtube.com/watch?v=abcDEF_1234');input.oninput();assert(!all(card).some(n=>n.tag==='a'));
 api.youtubeMetadataConsent({grants:{},youtube_metadata_available:false});assert.equal(find(content.children[1],'Разрешить сведения о видео на час').disabled,true);
 api.youtubeMetadataConsent({grants:{},youtube_metadata_available:true});await find(content.children[2],'Разрешить сведения о видео на час').onclick();assert.equal(calls.at(-1).body.enabled,true);
 api.youtubeMetadataConsent({grants:{youtube_metadata:1},youtube_metadata_available:false});await find(content.children[3],'Отозвать разрешение').onclick();assert.equal(calls.at(-1).body.enabled,false);assert.equal(shows,2);
 process.stdout.write('ok');
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class MiniYoutubeUI(unittest.TestCase):
    def test_lookup_confirmation_and_consent_controls(self):
        html = render("synthetic")
        self.assertIn(
            "if(view==='documents'){youtubeMetadataCard(ticket);await showDocuments(ticket);return}",
            html,
        )
        card = (
            "function youtubeMetadataCard("
            + html.split("function youtubeMetadataCard(", 1)[1].split(
                "\nfunction redactPastedLinks(", 1
            )[0]
        )
        settings = (
            "function youtubeMetadataConsent("
            + html.split("function youtubeMetadataConsent(", 1)[1].split(
                "\nfunction pageReadConsent(", 1
            )[0]
        )
        result = subprocess.run(
            [NODE, "-e", HARNESS],
            input=json.dumps(card + "\n" + settings),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "ok")
