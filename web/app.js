const $ = (id) => document.getElementById(id);
const paths = {
  chat: '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H9l-5 2 1.3-4A7.5 7.5 0 1 1 20 11.5Z"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  'arrow-up': '<path d="M12 20V4m-6 6 6-6 6 6"/>',
  right: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  edit: '<path d="m14 6 4 4M5 19l4-1L20 7l-4-4L5 14l-1 6Z"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  pin: '<path d="m15 3 6 6-3 1-3 4v4l-3-1-3-3-1-3h4l4-3-1-5ZM9 15l-6 6"/>',
  brush: '<path d="m12 10 5.5-6a2.1 2.1 0 0 1 3 3l-6 5.5M4 15l6-6 6 6-6 6H4v-6Zm2 6 3-3m2-2 2-2"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5m4-5v5"/>',
  resize: '<path d="M3 12h18m-14-4-4 4 4 4m10-8 4 4-4 4"/>',
  sidebar: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m4-8h5m-2-2 2 2-2 2"/>',
};
function icon(node, name) {
  node.setAttribute('aria-hidden', 'true');
  node.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;
}
document.querySelectorAll('[data-icon]').forEach((node) => icon(node, node.dataset.icon));

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, action, style = 'button') {
  const node = el('button', style, text);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}
async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Сервис недоступен.');
  return data;
}

const examples = [
  ['Договоры', 'Какой срок оплаты по договору Д-42/2026?'],
  ['Поставка', 'Какая дата считается датой поставки по договору Д-42/2026?'],
  ['Другой договор', 'Какой срок оплаты по договору Д-58/2026?'],
];
for (const [label, question] of examples) {
  const card = button(undefined, () => {
    $('question').value = question;
    $('question').focus();
  }, 'example');
  const heading = el('span', 'example-header', label);
  const arrow = el('span', 'ico');
  icon(arrow, 'right');
  heading.append(arrow);
  card.append(heading, el('span', 'example-copy', question));
  $('examples').append(card);
}

const statusLabels = {
  dialogue: 'Диалог',
  answer: 'Ответ по базе', partial: 'Ответ с ограничениями', clarify: 'Нужно уточнение',
  missing: 'В базе недостаточно данных', refusal: 'Отказ', outside: 'Вне темы', technical: 'Ошибка',
};
const storageKey = 'psb-web.chats.v1';
const pending = new Map();
let chats = [];
let activeId = null;
if (matchMedia('(max-width: 620px)').matches) $('chat-history').open = false;
try {
  const saved = JSON.parse(localStorage.getItem(storageKey));
  if (Array.isArray(saved?.chats)) {
    chats = saved.chats.filter((chat) => typeof chat?.id === 'string' && Array.isArray(chat.exchanges)
      && chat.exchanges.every((entry) => typeof entry?.question === 'string' && typeof entry.data?.answer === 'string'));
    if (chats.some((chat) => chat.id === saved.activeId)) activeId = saved.activeId;
  }
} catch {
  // The chat still works with storage disabled or a stale local record.
}
function persist() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({
      chats: chats.filter((chat) => chat.exchanges.length || chat.cleared), activeId,
    }));
  } catch {
    $('history-notice').textContent = 'Историю не удалось сохранить в браузере.';
    $('history-notice').hidden = false;
  }
}
let panelVersion = 0;
let panelTrigger;
const catalog = request('/api/documents').catch(() => null);
catalog.then((data) => {
  if (data?.mode === 'offline') {
    $('mode').hidden = false;
    $('mode-label').textContent = 'Демо-версия';
  }
});

function openPanel(title, trigger) {
  if ($('drawer').hidden) panelTrigger = trigger;
  $('drawer-title').textContent = title;
  $('drawer-body').replaceChildren();
  $('drawer-body').scrollTop = 0;
  $('drawer').hidden = false;
  $('library-nav').classList.toggle('active', title === 'База документов');
  $('chat-nav').classList.toggle('active', title !== 'База документов');
  $('close-drawer').focus();
  return ++panelVersion;
}
function closePanel() {
  panelVersion++;
  $('drawer').hidden = true;
  $('library-nav').classList.remove('active');
  $('chat-nav').classList.add('active');
  if (panelTrigger?.isConnected) panelTrigger.focus();
}
$('close-drawer').addEventListener('click', closePanel);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !$('drawer').hidden && !document.querySelector('dialog[open]')) closePanel();
});
$('chat-nav').addEventListener('click', () => {
  closePanel();
  $('question').focus();
});

function openSource(source, trigger) {
  openPanel('Источник ответа', trigger);
  const body = $('drawer-body');
  body.append(el('h3', '', source.document));
  const meta = [source.locator, source.as_of && 'Выгрузка ' + source.as_of,
    'Строки ' + source.lines.join('–')].filter(Boolean);
  body.append(el('div', 'meta', meta.join(' · ')));
  body.append(el('blockquote', '', source.quote));
  body.append(button('Открыть весь документ', () => openDocument(source.document_id, source.lines)));
}
async function openDocument(id, range, trigger) {
  const version = openPanel('Документ', trigger);
  const body = $('drawer-body');
  body.append(el('p', 'meta', 'Открываем документ…'));
  try {
    const doc = await request('/api/documents/' + encodeURIComponent(id));
    if (version !== panelVersion) return;
    $('drawer-title').textContent = doc.title;
    const meta = [doc.revision && 'Редакция от ' + doc.revision, doc.until && 'Утратил силу с ' + doc.until,
      doc.snapshot && 'Выгрузка ' + doc.snapshot].filter(Boolean);
    body.replaceChildren(button('К списку документов', (event) => openLibrary(event.currentTarget)));
    if (meta.length) body.append(el('div', 'meta', meta.join(' · ')));
    const lines = el('ol', 'document-lines');
    doc.lines.forEach((line, index) => {
      const selected = range && index + 1 >= range[0] && index + 1 <= range[1];
      lines.append(el('li', selected ? 'highlight' : '', line || ' '));
    });
    body.append(lines);
    lines.querySelector('.highlight')?.scrollIntoView({ block: 'center' });
  } catch {
    if (version === panelVersion) body.replaceChildren(el('p', '', 'Не удалось открыть документ.'));
  }
}
async function openLibrary(trigger) {
  const version = openPanel('База документов', trigger);
  const data = await catalog;
  if (version !== panelVersion) return;
  const body = $('drawer-body');
  if (!data) {
    body.append(el('p', '', 'Не удалось загрузить список документов. Обновите страницу.'));
    return;
  }
  const filter = el('input', 'doc-search');
  filter.type = 'search';
  filter.placeholder = 'Найти документ';
  filter.setAttribute('aria-label', filter.placeholder);
  const list = el('div', 'doc-list');
  function render() {
    const term = filter.value.trim().toLocaleLowerCase('ru');
    const matches = data.documents.filter((doc) => doc.title.toLocaleLowerCase('ru').includes(term));
    list.replaceChildren(...matches.map((doc) =>
      button(doc.title, (event) => openDocument(doc.id, null, event.currentTarget))));
    if (!matches.length) list.append(el('p', 'meta', 'Документы не найдены.'));
  }
  filter.addEventListener('input', render);
  body.append(filter, list);
  render();
}
$('library-nav').addEventListener('click', (event) => openLibrary(event.currentTarget));

function scrollToEnd() {
  $('scroll').scrollTop = $('scroll').scrollHeight;
}
const clockFormat = new Intl.DateTimeFormat('ru-RU', {hour: '2-digit', minute: '2-digit'});
const dateTimeFormat = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'medium', timeStyle: 'short'});
function messageTime(value, label) {
  const time = el('time', 'message-time', clockFormat.format(value));
  time.dateTime = new Date(value).toISOString();
  time.title = label + ': ' + dateTimeFormat.format(value);
  time.setAttribute('aria-label', time.title);
  return time;
}

function renderAnswer(data, answeredAt, durationMs) {
  const turn = el('div', 'assistant-turn');
  const node = el('article', 'answer');
  const head = el('div', 'answer-head');
  const status = el('span', 'status', statusLabels[data.status] ?? 'Ответ');
  status.dataset.status = data.status;
  head.append(status);
  const content = el('div');
  node.replaceChildren(head, content);
  if (data.status === 'refusal' || !data.blocks?.length) {
    content.append(el('p', '', data.status === 'refusal' ? data.answer.split('\n')[0] : data.answer));
  }
  for (const block of data.blocks ?? []) {
    const point = el('section', 'point');
    point.append(el('p', '', block.text));
    const sources = el('div', 'sources');
    sources.setAttribute('aria-label', 'Источники этого вывода');
    for (const citation of block.citations) {
      sources.append(button([citation.document, citation.locator].filter(Boolean).join(' · '),
        (event) => openSource(citation, event.currentTarget), 'source-button'));
    }
    point.append(sources);
    content.append(point);
  }
  if (data.blocks?.length && data.message) content.append(el('p', '', data.message));
  const controls = el('div', 'message-actions assistant-actions');
  addCopyAction(controls, data.answer, content, 'Скопировать ответ');
  if (Number.isFinite(answeredAt)) {
    const time = messageTime(answeredAt, 'Ответ получен');
    time.classList.add('message-clock');
    controls.append(time);
  }
  if (Number.isFinite(durationMs)) {
    const seconds = durationMs / 1000;
    const duration = seconds < 1 ? '< 1 с' : Math.round(seconds) + ' с';
    const elapsed = el('span', 'message-time', duration);
    elapsed.title = 'Время ожидания ответа: ' + duration;
    elapsed.setAttribute('aria-label', elapsed.title);
    controls.append(elapsed);
  }
  turn.append(node, controls);
  return turn;
}

let renamingChat;
$('rename-cancel').addEventListener('click', () => $('rename-dialog').close());
$('rename-dialog').addEventListener('close', () => { renamingChat = null; });
$('chat-name').addEventListener('input', () => $('chat-name').setCustomValidity(''));
$('rename-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const field = $('chat-name');
  const title = field.value.trim();
  if (!title) {
    field.setCustomValidity('Введите название чата.');
    field.reportValidity();
    return;
  }
  if (!renamingChat) return;
  const chat = renamingChat;
  chat.title = title;
  $('rename-dialog').close();
  persist();
  renderChats();
  document.getElementById('rename-' + chat.id)?.focus();
});

const titlePreview = $('chat-title-preview');
function showChatTitle(entry, title) {
  titlePreview.textContent = title;
  titlePreview.style.maxWidth = '';
  titlePreview.hidden = false;
  const cell = entry.getBoundingClientRect();
  const edge = $('chat-sidebar').getBoundingClientRect().right + 10;
  const fitsBesideSidebar = innerWidth - edge - 8 >= 140;
  if (fitsBesideSidebar) titlePreview.style.maxWidth = Math.min(340, innerWidth - edge - 8) + 'px';
  const x = fitsBesideSidebar ? edge : Math.max(8, Math.min(cell.left, innerWidth - titlePreview.offsetWidth - 8));
  const preferredTop = fitsBesideSidebar
    ? cell.top + (cell.height - titlePreview.offsetHeight) / 2 : cell.bottom + 6;
  const y = Math.max(8, Math.min(preferredTop, innerHeight - titlePreview.offsetHeight - 8));
  titlePreview.style.left = x + 'px';
  titlePreview.style.top = y + 'px';
}
function hideChatTitle() {
  titlePreview.hidden = true;
}
$('chat-list').addEventListener('scroll', hideChatTitle);

function renderChats() {
  hideChatTitle();
  $('chat-list').replaceChildren();
  const ordered = [...chats].sort((a, b) => (b.pinnedAt || 0) - (a.pinnedAt || 0));
  for (const chat of ordered) {
    const title = chat.title || 'Диалог';
    const entry = button(title, () => {
      activeId = chat.id;
      closePanel();
      $('question').value = '';
      if (matchMedia('(max-width: 620px)').matches) $('chat-history').open = false;
      renderConversation();
      renderChats();
      persist();
      $('question').focus();
    }, 'chat-entry');
    entry.addEventListener('mouseenter', () => showChatTitle(entry, title));
    entry.addEventListener('mouseleave', hideChatTitle);
    entry.addEventListener('focus', () => {
      if (entry.matches(':focus-visible')) showChatTitle(entry, title);
    });
    entry.addEventListener('blur', hideChatTitle);
    if (chat.pinnedAt) {
      const pin = el('span', 'ico pinned-mark');
      pin.title = 'Закреплённый чат';
      icon(pin, 'pin');
      entry.prepend(pin);
      entry.setAttribute('aria-description', 'Закреплённый чат');
    }
    if (chat.id === activeId) entry.setAttribute('aria-current', 'true');
    const rename = button(undefined, () => {
      renamingChat = chat;
      const field = $('chat-name');
      field.setCustomValidity('');
      field.value = title;
      $('rename-dialog').showModal();
      field.select();
    }, 'chat-rename');
    rename.id = 'rename-' + chat.id;
    rename.setAttribute('aria-label', 'Переименовать чат: ' + title);
    rename.title = 'Переименовать чат';
    const pencil = el('span', 'ico');
    icon(pencil, 'edit');
    rename.append(pencil);
    const row = el('div', 'chat-row');
    const menu = el('details', 'row-chat-tools');
    const trigger = el('summary', 'chat-rename', '⋯');
    trigger.id = 'chat-menu-' + chat.id;
    trigger.setAttribute('aria-label', 'Действия с чатом: ' + title);
    trigger.title = 'Действия с чатом';
    menu.append(trigger);
    const actions = el('div', 'row-chat-actions');
    actions.append(
      chatMenuButton('pin', pinLabel(chat), () => togglePin(chat)),
      chatMenuButton('brush', 'Очистить', () => confirmChatAction(chat, false)),
      chatMenuButton('trash', 'Удалить', () => confirmChatAction(chat, true)),
    );
    actions.children[1].disabled = pending.has(chat.id) || !chat.exchanges.length;
    actions.children[2].disabled = pending.has(chat.id);
    actions.hidden = true;
    menu.addEventListener('toggle', () => { actions.hidden = !menu.open; });
    row.append(entry, rename, menu, actions);
    $('chat-list').append(row);
  }
  if (!chats.length) $('chat-list').append(el('p', 'history-notice', 'Здесь появятся ваши диалоги.'));
}

const editDialog = $('edit-message-dialog');
const editField = $('edit-message-text');
let editing;
$('edit-message-cancel').addEventListener('click', () => {
  if (!$('edit-message-save').disabled) editDialog.close();
});
editField.addEventListener('input', () => editField.setCustomValidity(''));
$('edit-message-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!editing || pending.has(editing.chat.id)) return;
  const question = editField.value.trim();
  if (!question) {
    editField.setCustomValidity('Введите текст вопроса.');
    editField.reportValidity();
    return;
  }
  const { chat, index } = editing;
  if (question === chat.exchanges[index].question) {
    editDialog.close();
    return;
  }
  $('edit-message-save').disabled = true;
  $('edit-message-cancel').disabled = true;
  $('edit-message-save').textContent = 'Получаем ответ…';
  $('edit-message-error').hidden = true;
  try {
    closePanel();
    await submitQuestion(chat, question, index);
    if (editDialog.open) editDialog.close();
    if (activeId === chat.id) $('question').focus();
  } catch {
    if (editDialog.open) {
      $('edit-message-error').textContent = 'Не удалось получить новый ответ. Можно повторить попытку.';
      $('edit-message-error').hidden = false;
    }
  } finally {
    $('edit-message-save').disabled = false;
    $('edit-message-cancel').disabled = false;
    $('edit-message-save').textContent = 'Сохранить и ответить';
  }
});
editDialog.addEventListener('cancel', (event) => {
  if ($('edit-message-save').disabled) event.preventDefault();
});

function addCopyAction(controls, text, content, label) {
  const feedback = el('span', 'sr-only');
  feedback.setAttribute('role', 'status');
  let reset;
  const copy = messageAction('copy', label, async () => {
    clearTimeout(reset);
    const tooltip = copy.querySelector('.action-tooltip');
    try {
      await navigator.clipboard.writeText(text);
      tooltip.textContent = 'Скопировано';
      feedback.textContent = 'Текст скопирован.';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(content);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      tooltip.textContent = 'Текст выделен';
      feedback.textContent = 'Текст выделен. Скопируйте его вручную.';
    }
    reset = setTimeout(() => { tooltip.textContent = label; }, 2000);
  });
  controls.append(copy, feedback);
}

function userMessage(chat, question, index, sentAt) {
  const row = el('div', 'user-turn');
  const content = el('div', 'user-message', question);
  row.append(content);
  const controls = el('div', 'message-actions');
  addCopyAction(controls, question, content, 'Скопировать сообщение');
  if (index !== undefined) {
    const edit = messageAction('edit', 'Редактировать сообщение', () => {
      if (pending.has(chat.id)) return;
      editing = { chat, index };
      editField.value = question;
      editField.setCustomValidity('');
      $('edit-message-note').hidden = index === chat.exchanges.length - 1;
      $('edit-message-error').hidden = true;
      editDialog.showModal();
      editField.focus();
    });
    edit.disabled = pending.has(chat.id);
    controls.append(edit);
  }
  if (Number.isFinite(sentAt)) {
    const time = messageTime(sentAt, 'Вопрос отправлен');
    time.classList.add('message-clock');
    controls.prepend(time);
  }
  row.append(controls);
  return row;
}

function messageAction(symbol, label, action) {
  const control = button(undefined, action, 'message-action');
  control.setAttribute('aria-label', label);
  const image = el('span', 'ico');
  icon(image, symbol);
  const tooltip = el('span', 'action-tooltip', label);
  tooltip.setAttribute('aria-hidden', 'true');
  control.append(image, tooltip);
  return control;
}

const chatTools = $('chat-tools');
const actionDialog = $('chat-action-dialog');
let chatAction;
function chatMenuButton(symbol, label, action) {
  const control = button(undefined, action, 'button chat-menu-item');
  control.classList.toggle('danger-text', symbol === 'trash');
  const graphic = el('span', 'ico');
  icon(graphic, symbol);
  control.append(graphic, el('span', '', label));
  return control;
}
function pinLabel(chat) {
  return chat.pinnedAt ? 'Открепить' : 'Закрепить';
}
function togglePin(chat) {
  if (!chat) return;
  chat.pinnedAt = chat.pinnedAt ? null : Date.now();
  persist();
  renderChats();
  const current = activeChat();
  if (current) $('pin-chat-label').textContent = pinLabel(current);
  chatTools.open = false;
  document.getElementById('chat-menu-' + chat.id)?.focus();
}
function activeChat() {
  return chats.find((item) => item.id === activeId);
}
function confirmChatAction(chat, remove) {
  if (!chat || pending.has(chat.id) || (!remove && !chat.exchanges.length)) return;
  chatAction = { chat, remove };
  const label = remove ? 'Удалить чат' : 'Очистить чат';
  $('chat-action-title').textContent = label + '?';
  $('chat-action-description').textContent = remove
    ? `Чат «${chat.title}» и вся его переписка будут удалены.`
    : 'Все сообщения в этом чате будут удалены. Название и сам чат сохранятся.';
  $('chat-action-confirm').textContent = label;
  actionDialog.showModal();
}
$('pin-chat').addEventListener('click', () => togglePin(activeChat()));
$('clear-chat').addEventListener('click', () => confirmChatAction(activeChat(), false));
$('delete-chat').addEventListener('click', () => confirmChatAction(activeChat(), true));
$('chat-action-cancel').addEventListener('click', () => actionDialog.close());
$('chat-action-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (!chatAction || pending.has(chatAction.chat.id)) return;
  const { chat, remove } = chatAction;
  const wasActive = activeId === chat.id;
  if (remove) {
    chats = chats.filter((item) => item.id !== chat.id);
    if (wasActive) activeId = null;
  } else {
    chat.exchanges = [];
    chat.cleared = true;
    delete chat.error;
  }
  actionDialog.close();
  chatTools.open = false;
  if (wasActive) {
    closePanel();
    $('question').value = '';
  }
  persist();
  renderChats();
  if (wasActive) {
    renderConversation();
    $('question').focus();
  }
});
document.addEventListener('click', (event) => {
  if (!chatTools.contains(event.target)) chatTools.open = false;
  document.querySelectorAll('.row-chat-tools[open]').forEach((menu) => {
    if (!menu.closest('.chat-row').contains(event.target)) menu.open = false;
  });
});

function renderConversation() {
  const chat = chats.find((item) => item.id === activeId);
  const inflight = pending.get(activeId);
  chatTools.hidden = !chat;
  if (!chat) chatTools.open = false;
  if (chat) $('pin-chat-label').textContent = pinLabel(chat);
  $('clear-chat').disabled = Boolean(inflight) || !chat?.exchanges.length;
  $('delete-chat').disabled = Boolean(inflight);
  $('welcome').hidden = Boolean(chat?.exchanges.length || chat?.error || inflight);
  $('send').disabled = Boolean(inflight);
  const messages = $('messages');
  messages.replaceChildren();
  for (const [index, { question, data, sentAt, answeredAt, durationMs }] of (chat?.exchanges ?? []).entries()) {
    messages.append(userMessage(chat, question, index, sentAt), renderAnswer(data, answeredAt, durationMs));
  }
  if (inflight) {
    messages.append(userMessage(chat, inflight.question, undefined, inflight.sentAt),
      el('article', 'answer', 'Ищем основания в базе документов…'));
  } else if (chat?.error) {
    messages.append(renderAnswer({ status: 'technical', answer: chat.error }));
  }
  scrollToEnd();
}

async function submitQuestion(chat, question, index = chat.exchanges.length) {
  const prefix = chat.exchanges.slice(0, index);
  delete chat.error;
  const sentAt = Date.now();
  const started = performance.now();
  pending.set(chat.id, { question, sentAt });
  renderChats();
  renderConversation();
  const messages = prefix.slice(-8).flatMap((entry) => [
    { role: 'user', content: entry.question }, { role: 'assistant', content: entry.data.answer.slice(0, 4000) },
  ]);
  messages.push({ role: 'user', content: question });
  try {
    const data = await request('/api/chat', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ messages }) });
    if (index < chat.exchanges.length && data.status === 'technical') throw new Error(data.answer);
    chat.exchanges = [...prefix, { question, data, sentAt, answeredAt: Date.now(), durationMs: performance.now() - started }];
    persist();
  } finally {
    pending.delete(chat.id);
    renderChats();
    if (activeId === chat.id) renderConversation();
  }
}

$('composer').addEventListener('submit', async (event) => {
  event.preventDefault();
  const question = $('question').value.trim();
  if (!question || pending.has(activeId)) return;
  let chat = chats.find((item) => item.id === activeId);
  if (!chat) {
    chat = { id: crypto.randomUUID(), title: question.replace(/\s+/g, ' ').slice(0, 100), exchanges: [] };
    chats.unshift(chat);
    activeId = chat.id;
  }
  $('question').value = '';
  try {
    await submitQuestion(chat, question);
  } catch (error) {
    chat.error = error.message;
    if (activeId === chat.id) {
      if (!$('question').value) $('question').value = question;
      renderConversation();
    }
  }
});
$('question').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $('composer').requestSubmit();
  }
});
$('reset').addEventListener('click', () => {
  activeId = null;
  $('question').value = '';
  closePanel();
  renderChats();
  renderConversation();
  persist();
  $('question').focus();
});
const shell = document.querySelector('.shell');
const sidebar = $('chat-sidebar');
const divider = $('sidebar-divider');
const showSidebar = $('show-sidebar');
const sidebarStorage = 'psb-web.sidebar.v1';
const minSidebar = 184;
const collapseThreshold = minSidebar - 22;
let sidebarWidth;
let sidebarHidden = false;
let drag;
try {
  const saved = JSON.parse(localStorage.getItem(sidebarStorage));
  sidebarWidth = Number.isFinite(saved?.width) ? saved.width : undefined;
  sidebarHidden = saved?.hidden === true;
} catch {
  // Default layout works without browser storage.
}
function maxSidebar() {
  return Math.max(minSidebar, Math.min(420, innerWidth - 360));
}
function boundedSidebar(width) {
  return Math.round(Math.min(maxSidebar(), Math.max(minSidebar, width)));
}
function applySidebar(save = false) {
  const width = boundedSidebar(sidebarWidth ?? parseFloat(getComputedStyle(shell).getPropertyValue('--sidebar-default')));
  shell.style.setProperty('--sidebar-width', width + 'px');
  shell.classList.toggle('sidebar-hidden', sidebarHidden);
  sidebar.hidden = sidebarHidden;
  showSidebar.hidden = !sidebarHidden;
  divider.setAttribute('aria-valuemin', minSidebar);
  divider.setAttribute('aria-valuemax', maxSidebar());
  divider.setAttribute('aria-valuenow', width);
  divider.setAttribute('aria-valuetext', width + ' пикселей. Home — скрыть панель');
  hideChatTitle();
  if (save) {
    try {
      localStorage.setItem(sidebarStorage, JSON.stringify({ width: sidebarWidth, hidden: sidebarHidden }));
    } catch {
      // The current layout is still available for this tab.
    }
  }
}
function collapseSidebar() {
  sidebarHidden = true;
  applySidebar(true);
  showSidebar.focus();
}
function restoreSidebar() {
  sidebarWidth = undefined;
  sidebarHidden = false;
  applySidebar(true);
  (matchMedia('(max-width: 620px)').matches ? $('reset') : divider).focus();
}
showSidebar.addEventListener('click', restoreSidebar);
divider.addEventListener('dblclick', restoreSidebar);
divider.addEventListener('pointerdown', (event) => {
  if (event.button !== 0 || drag) return;
  event.preventDefault();
  drag = { id: event.pointerId, start: event.clientX, width: sidebar.offsetWidth, previous: sidebarWidth };
  divider.setPointerCapture(event.pointerId);
  shell.classList.add('sidebar-resizing');
});
divider.addEventListener('pointermove', (event) => {
  if (event.pointerId !== drag?.id) return;
  const width = drag.width + event.clientX - drag.start;
  shell.classList.toggle('sidebar-collapse-ready', width <= collapseThreshold);
  sidebarWidth = boundedSidebar(width);
  applySidebar();
});
function finishResize(event, cancel) {
  if (event.pointerId !== drag?.id) return;
  const state = drag;
  drag = null;
  shell.classList.remove('sidebar-resizing', 'sidebar-collapse-ready');
  if (divider.hasPointerCapture(event.pointerId)) divider.releasePointerCapture(event.pointerId);
  if (cancel) {
    sidebarWidth = state.previous;
    applySidebar();
    return;
  }
  const width = state.width + event.clientX - state.start;
  if (width <= collapseThreshold) {
    collapseSidebar();
  } else {
    sidebarWidth = boundedSidebar(width);
    applySidebar(true);
  }
}
divider.addEventListener('pointerup', (event) => finishResize(event, false));
divider.addEventListener('pointercancel', (event) => finishResize(event, true));
divider.addEventListener('lostpointercapture', (event) => finishResize(event, true));
divider.addEventListener('keydown', (event) => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault();
  if (event.key === 'Home' || (event.key === 'ArrowLeft' && sidebar.offsetWidth <= minSidebar)) {
    collapseSidebar();
    return;
  }
  sidebarWidth = event.key === 'End' ? maxSidebar() : boundedSidebar(sidebar.offsetWidth + (event.key === 'ArrowLeft' ? -16 : 16));
  applySidebar(true);
});
window.addEventListener('resize', () => applySidebar());
applySidebar();
renderChats();
renderConversation();
