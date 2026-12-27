'use strict';

// A login owns its histories in memory only. Neither messages nor confirmation
// tokens are persisted in browser storage or copied into the page's attributes.
window.openChat = (() => {
  const histories = new WeakMap();
  const dialog = document.getElementById('chat');
  const find = selector => dialog.querySelector(selector);
  const questions = [
    ['clock', '今天有哪些还没打卡？', '今日计划'],
    ['box', '查看库存', '查库存'],
    ['bell', '哪些药快过期了？', '有效期']
  ];
  let view;

  function active(thread) {
    return dialog.open && thread === view && thread.user === ui.user && thread.pid === ui.profile;
  }

  function messageHTML(row) {
    const controls = row.token ? `
      <div class="chat-actions">
        <button id="chat-confirm" class="solid">${ico('check')}${esc(row.label)}</button>
        <button id="chat-cancel" class="outline">取消</button>
      </div>` : '';
    return `<div class="chat-row ${row.mine ? 'mine' : ''} ${row.bad ? 'warn' : ''}">
      ${!row.mine ? `<small>${ico('ai')} ${esc(row.source || '记录助手')}</small>` : ''}
      <div class="chat-bubble">${esc(row.text)}</div>${controls}
      ${row.status ? `<small>${esc(row.status)}</small>` : ''}
    </div>`;
  }

  function render(thread) {
    if (!active(thread)) return;
    const {rows, waiting} = thread;
    const log = find('#chat-log');
    find('#chat-intro').hidden = Boolean(rows.length);
    find('#chat-shortcuts').hidden = !rows.length;
    find('#chat-clear').hidden = !rows.length;
    log.innerHTML = rows.map(messageHTML).join('') + (waiting ?
      `<div class="chat-pending" role="status">${ico('ai')} 正在处理…</div>` : '');
    log.setAttribute('aria-busy', String(waiting));
    for (const input of dialog.querySelectorAll('button:not(#chat-close), select, textarea, input')) {
      input.disabled = waiting;
    }
    const scroller = find('#chat-scroll');
    scroller.scrollTop = scroller.scrollHeight;
    updateFile(thread);
  }

  function updateFile(thread) {
    const file = find('#chat-file').files[0];
    find('#chat-fileinfo').hidden = !file;
    find('#chat-filename').textContent = file?.name || '';
    find('#chat-message').placeholder = file ? '留空发送可分析清单' : '问问服药安排、库存或有效期';
    find('#chat-send').disabled = thread.waiting || (!file && !find('#chat-message').value.trim());
  }

  function cancelPreview(thread, status) {
    const preview = thread.rows.find(row => row.token);
    if (preview) {
      delete preview.token;
      preview.status = status;
    }
  }

  async function submit(thread, question, confirm = false, useFile = false) {
    if (!active(thread) || thread.waiting) return;
    const data = new FormData();
    const file = useFile && find('#chat-file').files[0];
    data.set('profile_id', thread.pid);
    if (confirm) {
      const preview = thread.rows.find(row => row.token);
      if (!preview) return;
      data.set('confirm_token', preview.token);
      cancelPreview(thread, '已提交确认');
    } else {
      const text = (question ?? find('#chat-message').value).trim();
      if (!file && !text) return;
      data.set('message', text);
      data.set('provider', find('#chat-provider').value);
      if (file) data.set('file', file);
      cancelPreview(thread, '已取消此次预览');
      thread.rows.push({mine: true, text: [file && '附件 · ' + file.name, text].filter(Boolean).join('\n')});
      if (useFile) {
        find('#chat-message').value = '';
        find('#chat-file').value = '';
      }
    }
    thread.waiting = true;
    render(thread);
    try {
      const answer = await api('/chat', 'POST', data);
      thread.rows.push({
        text: answer.reply, source: answer.model, label: answer.confirm_label,
        token: answer.confirm_token
      });
      if (answer.action === 'confirmed' && thread.user === ui.user) {
        try { await load(); }
        catch { thread.rows.push({bad: true, text: '修改已保存，页面刷新失败。请重新加载页面。'}); }
      }
    } catch (err) {
      const hint = confirm && err.network ? '请先核对药箱记录，再决定是否重新操作。' : '';
      thread.rows.push({bad: true, text: err.message + hint});
    } finally {
      thread.waiting = false;
      thread.rows = thread.rows.slice(-60);
      render(thread);
    }
  }

  function privacy() {
    const cloud = find('#chat-provider').value === 'cloud';
    const note = find('#chat-privacy');
    note.classList.toggle('cloud', cloud);
    note.textContent = cloud ? '查询文字将发往云端，请勿输入隐私。附件只在本地解析。'
      : '仅本地处理 · 只整理记录，不提供用药建议';
  }

  async function models(thread) {
    const select = find('#chat-provider');
    let info;
    try { info = await api('/models'); } catch { /* Rules remain available. */ }
    if (!active(thread) || !select.isConnected) return;
    const local = info?.ollama?.available;
    select.options[0].text = local ? '自动 · 优先本机' : '自动 · 本地规则';
    select.options[1].text = local ? '本机 · ' + info.ollama.model : '本机模型未连接';
    select.options[1].disabled = !local;
    if (thread.user.role === 'admin' && info?.cloud?.available) {
      select.add(new Option('云端 · ' + info.cloud.model, 'cloud'));
    }
  }

  function shortcuts(compact) {
    return questions.map(([icon, text, short], i) =>
      `<button type="button" data-question="${i}">${ico(icon)}${compact ? short : text}${compact ? '' : ico('right')}</button>`
    ).join('');
  }

  function open() {
    const user = ui.user;
    const pid = ui.profile;
    if (!user || !pid || !ui.data || dialog.open) return;
    if (!histories.has(user)) histories.set(user, new Map());
    const profiles = histories.get(user);
    if (!profiles.has(pid)) profiles.set(pid, {user, pid, rows: [], waiting: false});
    const thread = view = profiles.get(pid);
    const canWrite = user.role !== 'viewer';
    const name = ui.data.profiles.find(p => p.id === pid)?.name;
    dialog.setAttribute('aria-labelledby', 'chat-title');
    dialog.innerHTML = `
      <div class="chat-head">
        <h2 id="chat-title">${ico('ai')}记录助手</h2>
        <span class="chat-profile">${ico('person')}${esc(name)}</span>
        <button class="icon" id="chat-clear" title="清空当前档案的对话">清空</button>
        <button class="icon" id="chat-close" aria-label="关闭记录助手" autofocus>${ico('close')}</button>
      </div>
      <div id="chat-scroll">
        <div id="chat-intro">
          <img alt="" src="/static/mark.svg">
          <h3>想查哪条记录？</h3>
          <p>可以直接提问，或上传药箱清单。<br>${canWrite ? '修改记录前，会先请你确认。' : '当前为只读账号，可查询记录或分析清单。'}</p>
          <div class="chat-suggestions">${shortcuts(false)}</div>
          ${canWrite ? '<button type="button" class="chat-example" data-example>如何新增药品或补货？</button>' : ''}
        </div>
        <div id="chat-log" role="log" aria-label="当前档案对话记录" aria-relevant="additions"></div>
      </div>
      <div class="chat-bottom">
        <div id="chat-shortcuts" hidden>${shortcuts(true)}</div>
        <form id="chat-form">
          <input type="file" id="chat-file" accept=".txt,.csv,.json" hidden>
          <div id="chat-fileinfo" hidden>
            ${ico('file')}<span id="chat-filename"></span>
            ${canWrite ? '<button type="button" class="light" id="chat-import">批量入库</button>' : ''}
            <button type="button" class="icon" id="chat-remove" aria-label="移除附件">${ico('close')}</button>
          </div>
          <textarea maxlength="600" rows="2" id="chat-message" aria-label="输入消息"></textarea>
          <div class="chat-tools">
            <button type="button" class="icon" id="chat-attach" title="上传 TXT、CSV 或 JSON，最多 64 KB" aria-label="上传药箱清单">${ico('clip')}</button>
            <select id="chat-provider" aria-label="选择回答方式">
              <option value="auto">自动 · 优先本机</option>
              <option value="ollama" disabled>本机模型</option>
              <option value="rules">本地规则</option>
            </select>
            <button type="submit" class="solid" id="chat-send" aria-label="发送">${ico('send')}</button>
          </div>
        </form>
        <div class="chat-note">${ico('shield')}<span id="chat-privacy"></span></div>
      </div>`;

    const file = find('#chat-file');
    const message = find('#chat-message');
    file.onchange = () => {
      if (file.files[0]?.size > 65536) {
        file.value = '';
        thread.rows.push({bad: true, text: '附件不能超过 64 KB，请将清单分开上传。'});
        render(thread);
      }
      updateFile(thread);
    };
    message.oninput = () => updateFile(thread);
    message.onkeydown = e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        submit(thread, null, false, true);
      }
    };
    find('#chat-provider').onchange = privacy;
    find('#chat-form').onsubmit = e => { e.preventDefault(); submit(thread, null, false, true); };
    dialog.onclick = e => {
      const b = e.target.closest('button');
      if (!b || !active(thread)) return;
      if (b.id === 'chat-close') { dialog.close(); return; }
      if (thread.waiting) return;
      if (b.dataset.question !== undefined) return submit(thread, questions[b.dataset.question][1]);
      if (b.hasAttribute('data-example')) {
        thread.rows.push({text: '按下面的格式填写自己的记录。\n\n新增 晨光片 补剂 库存20片 有效期2030-12-31\n补货 晨光片 10片\n把晨光片的库存改为8片\n删除 晨光片\n\n也可点击回形针上传 TXT、CSV 或 JSON 清单，最多 50 条、64 KB。'});
        render(thread);
      }
      if (b.id === 'chat-clear') { thread.rows = []; render(thread); }
      if (b.id === 'chat-attach') file.click();
      if (b.id === 'chat-remove') { file.value = ''; updateFile(thread); }
      if (b.id === 'chat-import' && file.files.length) return submit(thread, '批量入库', false, true);
      if (b.id === 'chat-confirm') return submit(thread, null, true);
      if (b.id === 'chat-cancel') { cancelPreview(thread, '已取消，未修改药箱'); render(thread); }
    };
    dialog.onclose = () => {
      if (dialog.open) return;
      view = null;
      dialog.replaceChildren();
      dialog.onclick = dialog.onclose = null;
    };
    dialog.showModal();
    render(thread);
    privacy();
    models(thread);
  }
  return open;
})();
