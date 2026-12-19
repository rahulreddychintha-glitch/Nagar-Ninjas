import { apiFetch, escapeHtml, renderAvatar, showToast, timeAgo } from './api.js';

const convListEl = document.getElementById('dm-conversations');
const chatHeadEl = document.getElementById('dm-chat-head');
const msgWrapEl = document.getElementById('dm-messages');
const dmForm = document.getElementById('dm-form');
const dmInput = document.getElementById('dm-input');
const dmSendBtn = document.getElementById('dm-send-btn');

let activeOtherId = null;
let pollTimer = null;

async function loadConversations() {
  try {
    const data = await apiFetch('/api/messages/conversations');
    convListEl.innerHTML = data.conversations.map((c) => `
      <button type="button" class="dm-conv ${c.user.id === activeOtherId ? 'active' : ''}" data-user-id="${c.user.id}">
        ${renderAvatar(c.user, 'avatar-sm')}
        <div style="flex:1;min-width:0;">
          <div class="flex items-center justify-between gap-2">
            <strong style="font-size:13.5px;">@${escapeHtml(c.user.username)}</strong>
            ${c.unread_count ? `<span class="nav-badge" style="margin-left:0;">${c.unread_count}</span>` : ''}
          </div>
          <span class="hint" style="display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            ${c.last_message ? escapeHtml(c.last_message.message) : escapeHtml(c.user.location)}
          </span>
        </div>
      </button>`).join('');

    convListEl.querySelectorAll('.dm-conv').forEach((btn) => {
      btn.addEventListener('click', () => openThread(Number(btn.dataset.userId)));
    });

    if (!activeOtherId && data.conversations.length && window.innerWidth > 768) {
      openThread(data.conversations[0].user.id);
    }
  } catch (err) {
    convListEl.innerHTML = `<p class="hint" style="padding:16px;">${escapeHtml(err.message)}</p>`;
  }
}

async function openThread(otherId) {
  activeOtherId = otherId;
  dmInput.disabled = false;
  dmSendBtn.disabled = false;

  if (window.innerWidth <= 768) {
    document.getElementById('dm-list-pane').classList.add('hide-mobile');
    document.getElementById('dm-chat-pane').classList.remove('hide-mobile');
  }

  try {
    const data = await apiFetch(`/api/messages/${otherId}`);
    const u = data.other_user;
    chatHeadEl.innerHTML = `
      <button id="dm-back-btn-dyn" class="icon-btn" type="button" style="${window.innerWidth <= 768 ? '' : 'display:none;'}"><i class="fa-solid fa-arrow-left"></i></button>
      ${renderAvatar(u, 'avatar-sm')}
      <div>
        <strong style="display:block;font-size:14px;">${escapeHtml(u.full_name)} (@${escapeHtml(u.username)})</strong>
        <span class="hint">${escapeHtml(u.location)}</span>
      </div>`;
    const backBtn = document.getElementById('dm-back-btn-dyn');
    if (backBtn) {
      backBtn.addEventListener('click', () => {
        document.getElementById('dm-list-pane').classList.remove('hide-mobile');
        document.getElementById('dm-chat-pane').classList.add('hide-mobile');
      });
    }

    if (!data.messages.length) {
      msgWrapEl.innerHTML = '<div class="empty-state"><p>No messages yet. Say hello to collaborate on civic issues!</p></div>';
    } else {
      const myId = window.NN_USER?.id;
      msgWrapEl.innerHTML = data.messages.map((m) => `
        <div class="dm-bubble ${m.sender_id === myId ? 'mine' : 'theirs'}">
          ${escapeHtml(m.message)}
          <small>${timeAgo(m.created_at)}</small>
        </div>`).join('');
      msgWrapEl.scrollTop = msgWrapEl.scrollHeight;
    }

    document.querySelectorAll('.dm-conv').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.userId) === activeOtherId);
    });
  } catch (err) {
    showToast(err.message, 'error');
  }
}

dmForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!activeOtherId) return;
  const text = dmInput.value.trim();
  if (!text) return;
  try {
    await apiFetch(`/api/messages/${activeOtherId}`, { method: 'POST', body: { message: text } });
    dmInput.value = '';
    await openThread(activeOtherId);
    await loadConversations();
  } catch (err) {
    showToast(err.message, 'error');
  }
});

loadConversations();
clearInterval(pollTimer);
pollTimer = setInterval(() => {
  if (activeOtherId) openThread(activeOtherId);
}, 12000);
