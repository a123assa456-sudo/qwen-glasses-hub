'use strict';

const $ = (s) => document.querySelector(s);
let ticket = null;
let busy = false;

function parseLocation() {
  const m = /^\/support-review\/(wrev-[0-9a-f]{16,32})$/.exec(location.pathname);
  const noticeId = m ? m[1] : '';
  const token = location.hash.slice(1).trim();
  return { noticeId, token };
}

let loc = parseLocation();

async function request(action, extra = {}) {
  const headers = { Authorization: 'Bearer ' + loc.token };
  if (action) headers['Content-Type'] = 'application/json';
  const url =
    '/support-review/api/' +
    encodeURIComponent(loc.noticeId) +
    (action ? '/' + encodeURIComponent(action) : '');
  const resp = await fetch(url, {
    method: action ? 'POST' : 'GET',
    headers,
    cache: 'no-store',
    body: action
      ? JSON.stringify({
          revision: ticket.revision,
          payload_hash: ticket.payload_hash,
          ...extra,
        })
      : undefined,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || '请求失败 (' + resp.status + ')');
  return data;
}

async function load() {
  ticket = await request();
  $('#title').textContent = `工单 #${ticket.number} · ${ticket.projects[0].toUpperCase()} · 第${ticket.revision}版`;
  $('#meta').textContent = `角色：${ticket.role_id || '待核对'} · ${ticket.title || ''}`;
  $('#source').textContent = (ticket.source && ticket.source.text) || '';
  $('#reasons').textContent = (ticket.review_summary && ticket.review_summary.attention || []).join('\n');
  $('#compensation').textContent = (ticket.review_summary && ticket.review_summary.award || []).join('\n');
  $('#reply').value = ticket.reply_text || '';
  $('#approve').textContent = ticket.has_reward_proposal
    ? '批准奖励方案，交项目执行'
    : '审核通过，等待回发QQ';
  $('#review').hidden = false;
  $('#reply').readOnly = !!ticket.read_only;
  for (const id of ['approve', 'save', 'reject']) {
    $('#' + id).hidden = !!ticket.read_only;
  }
  if (ticket.read_only && ticket.history_notice) {
    $('#message').textContent = ticket.history_notice;
  }
}

function runAction(fn) {
  return async () => {
    if (busy || (ticket && ticket.read_only)) return;
    busy = true;
    document.querySelectorAll('button').forEach((b) => {
      b.disabled = true;
    });
    try {
      await fn();
    } catch (e) {
      $('#message').textContent = e.message || String(e);
    } finally {
      busy = false;
      document.querySelectorAll('button').forEach((b) => {
        b.disabled = false;
      });
    }
  };
}

$('#save').onclick = runAction(async () => {
  const d = await request('edit', { reply_text: $('#reply').value });
  if (d.notice_id && d.review_token) {
    loc = { noticeId: d.notice_id, token: d.review_token };
    history.replaceState(null, '', '/support-review/' + encodeURIComponent(loc.noticeId) + '#' + loc.token);
  }
  await load();
  $('#message').textContent = '修改已保存，请核对新稿后点击审核通过。';
});

$('#approve').onclick = runAction(async () => {
  if ($('#reply').value.trim() !== (ticket.reply_text || '').trim()) {
    throw new Error('请先点击“保存修改，重新审核”，再通过审核');
  }
  const d = await request('approve');
  $('#review').hidden = true;
  $('#message').textContent = d.next_action
    ? '奖励方案已批准，已交项目核验执行；后续新稿将再次送审。'
    : '已审核通过，等待下一轮回发QQ群。';
});

$('#reject').onclick = runAction(async () => {
  const reason = ($('#reason').value || '').trim();
  if (!reason) throw new Error('请填写打回意见');
  await request('reject', { reason });
  $('#review').hidden = true;
  $('#message').textContent = '已带审核意见打回项目，新回复仍需审核。';
});

if (!loc.noticeId || !loc.token) {
  $('#title').textContent = '审核链接不完整';
  $('#message').textContent = '请从微信通知中打开完整的审核链接。';
} else {
  load().catch((e) => {
    $('#title').textContent = '审核稿暂不可用';
    $('#message').textContent = e.message || String(e);
  });
}
