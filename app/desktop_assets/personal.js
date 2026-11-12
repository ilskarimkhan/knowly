/* Local-only experimental viewer. Never persist credentials or chat text in browser storage. */
window.addEventListener('knowlyready', async () => {
  const $ = id => document.getElementById('personal-' + id);
  const panel = document.getElementById('personal');
  const prefix = '/api/personal/telegram';
  let polling = null, pollGeneration = 0, working = false, rulesApplied = false;
  let reviewGeneration = 0, previewTimer = null;
  const text = (tag, value) => { const node = document.createElement(tag); node.textContent = value; return node; };
  async function api(path, method = 'GET', data) {
    const response = await window.knowly.request(prefix + path, {
      method, headers: data === undefined ? {} : {'Content-Type': 'application/json'},
      ...(data === undefined ? {} : {body: JSON.stringify(data)}), cache: 'no-store'
    });
    if (!response.ok) {
      const messages = {403: 'Доступ запрещён. Проверьте локальный профиль 18+, сетевой режим и разрешения.', 404: path === '/events/preview' ? 'Сообщение изменилось или исчезло. Обновите список.' : 'Личная сессия недоступна или эксперимент отключён.', 409: 'Состояние изменилось. Проверьте подключение и правила.', 422: 'Проверьте заполненные данные и выбранные чаты.', 429: 'Подождите минуту перед повторным запросом.', 502: 'Не удалось подтвердить запрос Telegram. Он мог быть поставлен в очередь; проверьте список позже.', 503: 'Не найдены зависимости или защищённое хранилище устройства.'};
      throw new Error(messages[response.status] || 'Не удалось выполнить действие. Повторите позже.');
    }
    return response.json();
  }
  async function run(fn) {
    if (working) return;
    working = true; $('status').textContent = 'Выполняем…';
    try { await fn(); } catch (error) { $('status').textContent = error.message || 'Не удалось выполнить действие.'; }
    finally { working = false; }
  }
  function clearQR() {
    pollGeneration++; if (polling) clearInterval(polling); polling = null;
    const canvas = $('canvas'); canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    $('qr').hidden = true;
  }
  function clearReview() {
    reviewGeneration++;
    if (previewTimer) clearInterval(previewTimer);
    previewTimer = null;
    $('events').replaceChildren();
  }
  function showStatus(data) {
    $('ready').hidden = data.state !== 'ready';
    $('password-box').hidden = data.state !== 'password_required';
    if (data.state !== 'ready' || !data.monitoring) { clearReview(); $('search-query').value = ''; $('search-topic').value = ''; }
    if (data.state === 'ready') {
      clearQR();
      $('refresh-qr').hidden = true;
      $('status').textContent = data.monitoring ? 'Наблюдение включено. Данные остаются только в локальном буфере.' : 'Подключено. Наблюдение на паузе.';
      if (data.coverage_gap) $('status').textContent += ' Были паузы или разрывы: пропущенные сообщения не восстанавливаются.';
      if (data.error === 'ordering_guard_full') $('status').textContent = 'Наблюдение остановлено: достигнут предел защиты от запоздавших сообщений. Отключите и снова подключите сессию; пропущенные события не восстанавливаются.';
      if (data.filtering === 'all_selected_text' && data.selected_count) $('status').textContent += ' В старой сессии фильтры не настроены: сохраните правила до запуска.';
    } else if (data.state === 'password_required') {
      clearQR(); $('refresh-qr').hidden = true; $('status').textContent = 'Введите пароль двухэтапной проверки Telegram.';
    } else if (data.state === 'disconnected') {
      clearQR(); $('refresh-qr').hidden = true; rulesApplied = false; $('status').textContent = 'Сессия не подключена.';
    } else if (data.state !== 'waiting_qr') {
      clearQR(); $('status').textContent = 'Состояние: ' + data.state + '. Проверьте подключение.';
    }
  }
  async function renderQR() {
    const data = await api('/qr/matrix');
    const matrix = data.matrix;
    if (!Array.isArray(matrix) || matrix.length < 21 || matrix.length > 177 || !matrix.every(row => Array.isArray(row) && row.length === matrix.length && row.every(v => typeof v === 'boolean'))) throw new Error('Не удалось отобразить QR-код.');
    clearQR();
    const canvas = $('canvas'), scale = 4; canvas.width = canvas.height = matrix.length * scale;
    const ctx = canvas.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height); ctx.fillStyle = '#000';
    matrix.forEach((row, y) => row.forEach((cell, x) => { if (cell) ctx.fillRect(x * scale, y * scale, scale, scale); }));
    $('qr').hidden = false; $('refresh-qr').hidden = false; $('status').textContent = 'Ожидаем вход через Telegram.';
    const generation = ++pollGeneration;
    polling = setInterval(async () => {
      if (generation !== pollGeneration) return;
      if (Date.now() / 1000 >= data.expires_at) { clearQR(); $('status').textContent = 'QR-код истёк. Запросите новый.'; return; }
      try { const state = await api('/status'); if (generation === pollGeneration && state.state !== 'waiting_qr') showStatus(state); }
      catch { if (generation === pollGeneration) { clearQR(); $('status').textContent = 'Подключение недоступно.'; } }
    }, 2000);
  }
  function label(container, title, control) { const node = text('label', title); node.append(control); container.append(node); return control; }
  function select(options, current) { const node = document.createElement('select'); options.forEach(([value, name]) => { const option = text('option', name); option.value = value; node.append(option); }); node.value = current; return node; }
  function words(value) { return value.split(',').map(v => v.trim()).filter(Boolean); }
  async function loadChats() {
    const [dialogs, configured] = await Promise.all([api('/chats'), api('/rules')]);
    const saved = new Map((configured.rules || []).map(rule => [rule.chat_id, rule]));
    const availableIds = new Set(dialogs.items.map(chat => chat.id));
    rulesApplied = configured.rules !== null && saved.size > 0 && saved.size === configured.selected_count && [...saved.keys()].every(id => availableIds.has(id));
    const list = $('chats'); list.replaceChildren();
    if (!dialogs.items.length) list.append(text('p', 'Чаты не найдены.'));
    if (dialogs.more_possible) list.append(text('p', 'Показаны первые 100 чатов; некоторые могут отсутствовать.'));
    if (configured.rules && [...saved.keys()].some(id => !availableIds.has(id))) list.append(text('p', 'Некоторые ранее выбранные чаты не видны в этом списке. Сохранение заменит прежний выбор.'));
    for (const chat of dialogs.items) {
      const existing = saved.get(chat.id), card = document.createElement('div'); card.className = 'personal-chat';
      const chosen = document.createElement('input'); chosen.type = 'checkbox'; chosen.checked = !!existing;
      const chatLabel = document.createElement('label'); chatLabel.append(chosen, document.createTextNode(' ' + (chat.title || 'Чат') + ' (' + chat.id + ')')); card.append(chatLabel);
      const topic = label(card, 'Тема', select([['study','Учёба'],['work','Работа'],['leisure','Развлечения'],['competitions','Конкурсы'],['other','Другое']], existing?.topic || 'study'));
      const direction = label(card, 'Какие сообщения', select([['incoming','Входящие'],['outgoing','Исходящие'],['all','Входящие и исходящие']], existing?.direction || 'incoming'));
      const maxAge = document.createElement('input'); maxAge.type = 'number'; maxAge.min = '1'; maxAge.max = '168'; maxAge.step = '1'; maxAge.value = String(existing?.max_age_hours ?? 24); label(card, 'Максимальный возраст сообщения (часы, 1–168)', maxAge);
      const include = document.createElement('input'); include.value = (existing?.include || []).join(', '); label(card, 'Искать слова или фразы через запятую', include);
      const exclude = document.createElement('input'); exclude.value = (existing?.exclude || []).join(', '); label(card, 'Исключить слова или фразы через запятую', exclude);
      const all = document.createElement('input'); all.type = 'checkbox'; all.checked = !!existing?.match_all; const allLabel = document.createElement('label'); allLabel.append(all, document.createTextNode(' Показывать весь подходящий текст этого чата')); card.append(allLabel);
      const review = document.createElement('input'); review.type = 'checkbox'; review.checked = !!existing?.review_unmatched; const reviewLabel = document.createElement('label'); reviewLabel.append(review, document.createTextNode(' Локально сохранять до 10 сообщений без совпадения слов для ручной проверки (общий лимит на все чаты). Действуют направление и исключения.')); card.append(reviewLabel);
      card.rule = () => chosen.checked ? {chat_id: chat.id, topic: topic.value, direction: direction.value, match_all: all.checked, review_unmatched: review.checked, max_age_hours: maxAge.value.trim() ? Number(maxAge.value) : null, include: words(include.value), exclude: words(exclude.value)} : null;
      list.append(card);
    }
    $('save').hidden = !dialogs.items.length;
    $('status').textContent = 'Выберите чаты и задайте отдельные правила. Сохранение остановит наблюдение и очистит буфер.';
  }
  function markUnsaved() { rulesApplied = false; $('status').textContent = 'Изменения не сохранены. До сохранения действуют прежние правила.'; }
  $('chats').addEventListener('input', markUnsaved);
  $('chats').addEventListener('change', markUnsaved);
  $('login').onclick = () => run(async () => {
    if (!$('ack').checked) throw new Error('Подтвердите права участников и условия платформы.');
    rulesApplied = false;
    const id = Number($('api-id').value), hash = $('api-hash').value;
    if (!Number.isInteger(id) || id < 1 || !/^[a-f\d]{32}$/i.test(hash)) throw new Error('Укажите корректные Telegram API ID и API hash.');
    try { await api('/login', 'POST', {api_id: id, api_hash: hash, acknowledges_personal_session: true, acknowledges_no_ai_or_cloud_sync: true}); }
    finally { $('api-hash').value = ''; }
    await renderQR();
  });
  $('refresh-qr').onclick = () => run(async () => { clearQR(); await api('/qr/refresh', 'POST'); await renderQR(); });
  $('restore').onclick = () => run(async () => { rulesApplied = false; clearQR(); showStatus(await api('/restore', 'POST')); });
  $('password-submit').onclick = () => run(async () => { const password = $('password').value; if (!password) throw new Error('Введите пароль.'); try { await api('/password', 'POST', {password}); } finally { $('password').value = ''; } showStatus(await api('/status')); });
  $('load-chats').onclick = () => run(loadChats);
  $('save').onclick = () => run(async () => {
    const rules = Array.from($('chats').querySelectorAll('.personal-chat'), card => card.rule()).filter(Boolean);
    if (!rules.length || rules.length > 30) throw new Error('Выберите от 1 до 30 чатов.');
    if (rules.some(rule => rule.match_all === !!rule.include.length)) throw new Error('Для каждого чата укажите слова или явно выберите весь текст.');
    if (rules.some(rule => !Number.isInteger(rule.max_age_hours) || rule.max_age_hours < 1 || rule.max_age_hours > 168)) throw new Error('Укажите возраст сообщения от 1 до 168 часов.');
    if (rules.some(rule => [...rule.include, ...rule.exclude].length > 40 || rule.include.length > 20 || rule.exclude.length > 20 || [...rule.include, ...rule.exclude].some(word => word.length > 80 || /[\x00-\x1f\x7f]/.test(word)))) throw new Error('Проверьте слова: не более 20 в каждом списке и 80 символов в слове.');
    if (!confirm('Заменить выбранные чаты и правила? Наблюдение остановится, буфер будет очищен.')) return;
    rulesApplied = false; clearReview();
    await api('/chats', 'PUT', {chat_ids: rules.map(rule => rule.chat_id)});
    await api('/rules', 'PUT', {rules});
    rulesApplied = true;
    $('status').textContent = 'Правила сохранены. Наблюдение на паузе; включите его отдельно.';
  });
  $('start').onclick = () => run(async () => { if (!$('monitor-ack').checked) throw new Error('Подтвердите права участников и условия платформы.'); const status = await api('/status'); if (!rulesApplied || status.filtering !== 'per_chat_rules' || !status.rules_ready) throw new Error('Сначала загрузите чаты и сохраните правила для каждого выбранного чата.'); showStatus(await api('/monitoring', 'PUT', {enabled:true, acknowledges_rights_and_platform_terms:true})); });
  $('pause').onclick = () => run(async () => { clearReview(); const state = await api('/monitoring', 'PUT', {enabled:false}); showStatus(state); });
  async function loadIndex(search = null) {
    clearReview();
    const generation = reviewGeneration, target = $('events');
    const data = search ? await api('/events/search', 'POST', search) : await api('/events/index');
    if (generation !== reviewGeneration) return;
    const gaps = data.gap_log;
    if (gaps && Array.isArray(gaps.items) && gaps.items.length) {
      const section = document.createElement('div');
      section.append(text('p', 'Обнаруженные паузы в этой сессии:'));
      const reasons = {user_pause:'пауза пользователя', connection_lost:'потеря соединения', policy_unavailable:'нет разрешения или сети', ordering_guard_full:'защита порядка событий', selection_changed:'изменение чатов', rules_changed:'изменение правил', rules_unconfirmed:'правила недоступны'};
      for (const gap of gaps.items) {
        const start = new Date(gap.detected_at).toLocaleString();
        const end = gap.resumed_at ? new Date(gap.resumed_at).toLocaleString() : 'наблюдение на паузе';
        section.append(text('p', (reasons[gap.reason] || 'пауза') + ': обнаружено ' + start + ' · ' + end));
      }
      if (gaps.omitted) section.append(text('p', 'Ранних записей не показано: ' + gaps.omitted + '.'));
      section.append(text('p', 'Время начала — момент обнаружения, не обязательно момент разрыва. Пропущенные сообщения не восстанавливаются.'));
      target.append(section);
    }
    if (gaps && Array.isArray(gaps.items) && !gaps.items.length) target.append(text('p', 'Обнаруженных пауз нет. История до текущей сессии неизвестна; полнота не подтверждена.'));
    if (data.coverage_gap) {
      const catchUp = text('button', 'Запросить повторную проверку обновлений'); catchUp.type = 'button';
      catchUp.onclick = () => run(async () => {
        if (!confirm('Telegram и его библиотека могут получить обновления всего аккаунта. В локальном буфере останутся только выбранные чаты с действующими фильтрами. Полнота не гарантируется, ИИ данные не получает. Продолжить?')) return;
        await api('/catch-up', 'POST', {acknowledges_account_wide:true, acknowledges_unverified:true});
        $('status').textContent = 'Запрос поставлен в очередь. Результат и полнота не подтверждены; обновите список позже.';
      });
      target.append(catchUp);
    }
    if (!data.items.length) target.append(text('p',search ? 'Ничего не найдено в текущем буфере.' : 'Буфер пуст.'));
    if (data.items.some(event => Array.isArray(event.review_hints) && (event.review_hints.includes('short_reply') || event.review_hints.includes('repeated_text')))) target.append(text('p','Подсказки основаны на тексте текущего буфера. Повтор или короткий ответ могут быть важными.'));
    async function toggleSnapshot(preview, button, path, body, closedLabel, openLabel) {
      if (previewTimer) clearInterval(previewTimer);
      previewTimer = null; reviewGeneration++;
      const current = reviewGeneration, wasOpen = !!preview.textContent;
      let previewBusy = false;
      for (const node of target.querySelectorAll('.personal-preview')) node.textContent = '';
      for (const node of target.querySelectorAll('.personal-preview-toggle')) node.textContent = 'Открыть';
      for (const node of target.querySelectorAll('.personal-context-toggle')) node.textContent = 'Открыть исходное сообщение';
      if (wasOpen) return;
      async function updatePreview() {
        if (previewBusy || current !== reviewGeneration) return;
        previewBusy = true;
        try {
          const result = await api(path, 'POST', body);
          if (current !== reviewGeneration) return;
          preview.textContent = result.item.text + (result.item.truncated ? '\n[текст сокращён]' : '');
          button.textContent = openLabel;
        } catch {
          if (current === reviewGeneration) { preview.textContent = ''; button.textContent = closedLabel; if (previewTimer) clearInterval(previewTimer); previewTimer = null; $('status').textContent = 'Не удалось перепроверить сообщение или его контекст. Обновите список.'; }
        } finally { previewBusy = false; }
      }
      await updatePreview();
      if (current === reviewGeneration && preview.textContent) previewTimer = setInterval(updatePreview, 5000);
    }
    const reviewCards = [];
    let reviewFilter = null;
    if (data.items.some(event => event.contextual_hint)) {
      const box = document.createElement('div');
      reviewFilter = select([['all','Все сообщения'],['normal','Без понижения'],['low','Пониженные'],['unmatched','Без совпадения с правилами или контекстом'],['unknown','Не оценены']], 'all');
      label(box, 'Показать в текущем буфере', reviewFilter);
      box.append(text('p', 'Это приблизительные подсказки по словам, повторам и связанным ответам, а не оценка важности или достоверности. Фильтр только скрывает карточки на экране; сообщения остаются в буфере.'));
      target.append(box);
    }
    for (const event of data.items) {
      const item = document.createElement('div'); item.className = 'personal-event';
      const hints = Array.isArray(event.review_hints) ? event.review_hints : [];
      const suggestion = event.contextual_hint, reasons = Array.isArray(suggestion?.reasons) ? suggestion.reasons : [];
      const priority = ['normal','low','unmatched'].includes(suggestion?.priority) ? suggestion.priority : 'unknown';
      item.append(text('p', (event.topic || 'Чат') + ' · ' + event.chat_id + (event.source_time ? ' · ' + new Date(event.source_time).toLocaleString() : '') + (event.match_category === 'unmatched' ? ' · без совпадения слов' : '') + (event.edited ? ' · изменено' : '') + (event.truncated ? ' · текст сокращён' : '') + (hints.includes('short_reply') ? ' · короткий ответ' : '') + (hints.includes('repeated_text') ? ' · похожий текст уже в буфере' : '') + (priority === 'low' ? ' · понижено для просмотра' : '') + (reasons.includes('reply_to_matching_message') ? ' · ответ на сообщение с ключевыми словами' : '')));
      const preview = text('p', '');
      const open = text('button', 'Открыть'); open.type = 'button'; open.className = 'personal-preview-toggle';
      const remove = text('button', 'Убрать из буфера'); remove.type = 'button';
      const body = {buffer_id: data.buffer_id, sequence: event.sequence};
      open.onclick = () => run(() => toggleSnapshot(preview, open, '/events/preview', body, 'Открыть', 'Скрыть'));
      remove.onclick = () => run(async () => {
        if (!confirm('Скрыть сообщение до завершения локальной сессии? В Telegram оно останется.')) return;
        clearReview();
        const result = await api('/events/dismiss', 'POST', body);
        $('search-query').value = ''; $('search-topic').value = '';
        await loadIndex();
        $('status').textContent = (result.monitoring_paused ? 'Сообщение скрыто, наблюдение остановлено: память защиты заполнена. Переподключитесь для продолжения. ' : result.removed ? 'Скрыто до завершения локальной сессии. В Telegram сообщение не изменено. ' : 'Сообщение уже исчезло из буфера. ') + $('status').textContent;
      });
      preview.className = 'personal-preview'; item.append(open, remove, preview); target.append(item);
      if (Number.isSafeInteger(event.reply_to_sequence)) {
        const context = text('button', 'Открыть исходное сообщение'), parentPreview = text('p', '');
        context.type = 'button'; context.className = 'personal-context-toggle'; parentPreview.className = 'personal-preview';
        const contextBody = {...body, context_sequence: event.reply_to_sequence};
        context.onclick = () => run(() => toggleSnapshot(parentPreview, context, '/events/context', contextBody, 'Открыть исходное сообщение', 'Скрыть исходное сообщение'));
        item.append(context, parentPreview);
      }
      reviewCards.push({item, priority});
    }
    if (reviewFilter) {
      reviewFilter.onchange = () => {
        reviewGeneration++; if (previewTimer) clearInterval(previewTimer); previewTimer = null;
        for (const node of target.querySelectorAll('.personal-preview')) node.textContent = '';
        for (const node of target.querySelectorAll('.personal-preview-toggle')) node.textContent = 'Открыть';
        for (const node of target.querySelectorAll('.personal-context-toggle')) node.textContent = 'Открыть исходное сообщение';
        for (const card of reviewCards) card.item.hidden = reviewFilter.value !== 'all' && card.priority !== reviewFilter.value;
      };
    }
    $('status').textContent = (search ? 'Найдено в текущем локальном буфере: ' : 'Локальный буфер: ') + data.items.length + '; потеряно при переполнении: ' + data.dropped + '; истекло: ' + (data.expired || 0) + '; отклонено по дате: ' + (data.stale_rejected || 0) + '. ' + (data.coverage_gap ? 'Были паузы: пропущенные сообщения не восстанавливаются.' : 'Не все сообщения сохраняются: проверьте правила и состояние соединения.');
  }
  $('events-button').onclick = () => run(async () => { $('search-query').value = ''; $('search-topic').value = ''; await loadIndex(); });
  $('search-button').onclick = () => run(async () => {
    const query = $('search-query').value.trim(), topic = $('search-topic').value;
    if (query.length < 2 || query.length > 120) throw new Error('Введите от 2 до 120 символов.');
    await loadIndex({query, ...(topic ? {topic} : {})});
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) { clearReview(); $('search-query').value = ''; $('search-topic').value = ''; } });
  $('disconnect').onclick = () => run(async () => { if (!confirm('Отключить личную сессию?')) return; rulesApplied = false; clearQR(); clearReview(); const result = await api('/session', 'DELETE'); $('chats').replaceChildren(); $('save').hidden = true; $('ready').hidden = true; $('status').textContent = result.local_removed && result.provider_revoked ? 'Сессия отключена.' : 'Отключение подтверждено не полностью. Проверьте Telegram → Настройки → Устройства.'; });
  $('profile').onclick = () => run(async () => {
    const country = $('country').value.trim().toUpperCase();
    if (!$('adult').checked || !/^[A-Z]{2}$/.test(country)) throw new Error('Подтвердите возраст 18+ и укажите код страны.');
    const response = await window.knowly.request('/api/runtime', {cache:'no-store'}); if (!response.ok) throw new Error('Не удалось получить настройки устройства.');
    const config = await response.json(); if (config.deployment_mode === 'local') throw new Error('Перезапустите локальное приложение в режиме hybrid или cloud.');
    if (!confirm('Изменить профиль? Действующие разрешения облачного ИИ будут отозваны.')) return;
    const saved = await window.knowly.request('/api/runtime/preferences', {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({mode:config.deployment_mode, age_group:'adult', country})});
    if (!saved.ok) throw new Error('Не удалось сохранить профиль.'); $('status').textContent = 'Профиль сохранён.';
  });
  try { const response = await window.knowly.request(prefix + '/status', {cache:'no-store'}); if (response.status === 404) return; panel.hidden = false; if (!response.ok) throw new Error('Настройка недоступна на этом устройстве.'); showStatus(await response.json()); }
  catch { panel.hidden = false; $('status').textContent = 'Настройка недоступна на этом устройстве.'; }
});

