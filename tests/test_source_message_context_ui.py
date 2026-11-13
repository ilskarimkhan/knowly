"""Node UI tests for source message context, relevance explanation, and proposal form."""

import json
import shutil
import subprocess
import unittest

from app.miniapp_shell import render

NODE = shutil.which("node")

HARNESS = r"""
const assert = require('node:assert/strict');
const source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

class E {
  constructor(tag, text = '', cls = '') {
    this.tag = tag;
    this.textContent = text;
    this.className = cls;
    this.children = [];
    this.value = '';
    this.checked = false;
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
  replaceChildren(...nodes) {
    this.children = nodes;
  }
}

const all = node => [node, ...node.children.flatMap(all)];

(async () => {
  const content = new E('main'), status = { textContent: '' }, state = { timezone: 'UTC' }, calls = [];
  let shows = 0, ids = 0, approved = true;
  const document = {
    hidden: false,
    createElement: (tag, cls) => new E(tag, '', cls),
    createTextNode: text => new E('text', text)
  };
  const element = (tag, text, cls) => new E(tag, text, cls);
  const button = (text, fn) => {
    const e = element('button', text);
    e.onclick = fn;
    return e;
  };
  const base = title => {
    const e = element('section', title);
    content.append(e);
    return e;
  };
  const action = fn => fn();
  const confirm = () => approved;
  const show = async () => { shows++; };
  const id = () => { ids++; return '00000000000000000000000000000002'; };

  const call = async (path, body) => {
    calls.push({ path, body });
    if (path === '/source-messages') {
      return {
        items: [{ id: 'target-msg', channel_id: '-456', occurred_at: '2030-01-01T12:00:00Z' }],
        channels: ['-456'],
        hours: 24
      };
    }
    if (path === '/source-message') {
      return {
        id: 'target-msg',
        text: 'Параграф 14, номера 120-125.',
        channel_id: '-456',
        occurred_at: '2030-01-01T12:00:00Z',
        review_token: 'b'.repeat(64),
        relevance_explanation: {
          summary: 'Найдено по поисковому совпадению: «параграф». Чат -456, период 24 ч.',
          signal: 'Обычный сигнал',
          matched_terms: ['параграф'],
          channel_id: '-456',
          hours: 24
        },
        context: [
          {
            id: 'before-msg',
            text: 'Коллеги, домашнее задание на пятницу:',
            channel_id: '-456',
            occurred_at: '2030-01-01T11:55:00Z',
            position: 'before',
            review_token: 'c'.repeat(64)
          },
          {
            id: 'after-msg',
            text: 'Сдавать строго в начале урока.',
            channel_id: '-456',
            occurred_at: '2030-01-01T12:05:00Z',
            position: 'after',
            review_token: 'd'.repeat(64)
          }
        ],
        filters: { hours: 24, chat_id: '-456', query: 'параграф' }
      };
    }
    if (path === '/source-message/proposal') {
      return { proposal_id: 'proposal-ctx-1', status: 'pending', reused: false };
    }
    if (path === '/proposals') {
      return { items: [] };
    }
    throw Error(path);
  };

  const api = new Function(
    'content', 'status', 'state', 'document', 'element', 'button', 'base', 'action', 'confirm', 'show', 'call', 'id',
    'let navVersion=0,documentQuestionEpoch=0,navigationEpoch=0,view="documents",selectedProposalId=null;'
    + source
    + ';return {showSourceMessages,showProposals,state:()=>({view,selectedProposalId,navVersion})}'
  )(content, status, state, document, element, button, base, action, confirm, show, call, id);

  // 1. Initial list with search query
  await api.showSourceMessages('параграф', { hours: 24, chat_id: '-456' });
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], {
    path: '/source-messages',
    body: { query: 'параграф', chat_id: '-456' }
  });

  const card = content.children[1];
  const find = label => {
    const e = all(card).find(n => n.tag === 'button' && n.textContent === label);
    assert(e, label);
    return e;
  };

  // 2. Open message: checks context and relevance rendering
  await find('Открыть сообщение').onclick();
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], {
    path: '/source-message',
    body: { message_id: 'target-msg', query: 'параграф', hours: 24, chat_id: '-456' }
  });

  // Verify relevance explanation is rendered
  const explanationNode = all(card).find(n => n.textContent && n.textContent.includes('Почему найдено: Найдено по поисковому совпадению: «параграф»'));
  assert(explanationNode, 'relevance explanation must be rendered in UI');

  // Verify context before is rendered
  const contextBeforeHeader = all(card).find(n => n.textContent === 'Контекст чата до сообщения:');
  assert(contextBeforeHeader, 'context before header must be present');
  const beforeTextNode = all(card).find(n => n.textContent === 'Коллеги, домашнее задание на пятницу:');
  assert(beforeTextNode, 'preceding context message must be displayed');

  // Verify target message text is rendered
  const targetHeader = all(card).find(n => n.textContent === 'Выбранное сообщение:');
  assert(targetHeader, 'target message header must be present');
  const targetTextNode = all(card).find(n => n.textContent === 'Параграф 14, номера 120-125.');
  assert(targetTextNode, 'target message must be displayed');

  // Verify context after is rendered
  const contextAfterHeader = all(card).find(n => n.textContent === 'Контекст чата после сообщения:');
  assert(contextAfterHeader, 'context after header must be present');
  const afterTextNode = all(card).find(n => n.textContent === 'Сдавать строго в начале урока.');
  assert(afterTextNode, 'subsequent context message must be displayed');

  // 3. Create proposal from opened message
  const title = all(card).find(n => n.tag === 'input' && n.maxLength === 300);
  const quote = all(card).find(n => n.tag === 'textarea' && n.maxLength === 1000);
  const rights = all(card).filter(n => n.tag === 'input' && n.type === 'checkbox').at(-1);

  title.value = 'Задание 120-125';
  quote.value = 'номера 120-125';
  rights.checked = true;

  await find('Подготовить предложение').onclick();
  assert.equal(calls.length, 3);
  assert.deepEqual(calls[2], {
    path: '/source-message/proposal',
    body: {
      message_id: 'target-msg',
      review_token: 'b'.repeat(64),
      request_id: '00000000000000000000000000000002',
      title: 'Задание 120-125',
      quote: 'номера 120-125',
      confirms_rights: true
    }
  });

  assert.equal(api.state().view, 'proposals');
  assert.equal(api.state().selectedProposalId, 'proposal-ctx-1');
  assert.equal(shows, 1);

  process.stdout.write('ok');
})().catch(e => {
  process.stderr.write(String(e.stack || e));
  process.exitCode = 1;
});
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class SourceMessageContextUITests(unittest.TestCase):
    def test_source_message_context_and_relevance_ui(self):
        html = render("synthetic")
        source = (
            "async function showSourceMessages(){"
            + html.split("async function showSourceMessages(){", 1)[1].split(
                "\nasync function showDocument(", 1
            )[0]
        )
        source += (
            "\nasync function showProposals("
            + html.split("async function showProposals(", 1)[1].split("\nlet cardPage=", 1)[0]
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
