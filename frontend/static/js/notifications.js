import { apiFetch, escapeHtml, showToast, timeAgo } from './api.js';

const listEl = document.getElementById('notifications-list');

const ICON_MAP = {
  submission: { icon: 'fa-circle-check', bg: '#f0fdf4', fg: '#15803d' },
  status_update: { icon: 'fa-arrows-rotate', bg: '#eff6ff', fg: '#1d4ed8' },
  comment: { icon: 'fa-comment', bg: '#fff7ed', fg: '#c2410c' },
  like: { icon: 'fa-heart', bg: '#fef2f2', fg: '#e11d48' },
  reply: { icon: 'fa-reply', bg: '#f0fdfa', fg: '#0f766e' },
  message: { icon: 'fa-paper-plane', bg: '#eef2ff', fg: '#4338ca' },
  follow: { icon: 'fa-user-plus', bg: '#f5f3ff', fg: '#6d28d9' },
  announcement: { icon: 'fa-bullhorn', bg: '#fefce8', fg: '#a16207' },
};

async function loadNotifications() {
  try {
    const data = await apiFetch('/api/notifications');
    if (!data.notifications.length) {
      listEl.innerHTML = '<div class="empty-state"><i class="fa-regular fa-bell"></i><p>You are all caught up!</p></div>';
      return;
    }
    listEl.innerHTML = data.notifications.map((n) => {
      const style = ICON_MAP[n.notification_type] || ICON_MAP.announcement;
      const href = n.report_id ? `/reports/${n.report_id}` : (n.notification_type === 'message' ? '/messages' : '#');
      return `
        <a href="${href}" class="notif-row ${n.is_read ? '' : 'unread'}" data-notif-id="${n.id}">
          <div style="width:38px;height:38px;border-radius:50%;background:${style.bg};color:${style.fg};display:grid;place-items:center;flex-shrink:0;">
            <i class="fa-solid ${style.icon}"></i>
          </div>
          <div style="flex:1;min-width:0;">
            <div style="font-size:13.5px;color:var(--text);">${escapeHtml(n.notification_text)}</div>
            <div class="hint" style="margin-top:2px;">${timeAgo(n.created_at)}</div>
          </div>
          ${n.is_read ? '' : '<span style="width:8px;height:8px;border-radius:50%;background:var(--brand);margin-top:6px;"></span>'}
        </a>`;
    }).join('');
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state"><p>${escapeHtml(err.message)}</p></div>`;
  }
}

document.getElementById('mark-all-read-btn').addEventListener('click', async () => {
  try {
    await apiFetch('/api/notifications/mark-read', { method: 'POST', body: {} });
    showToast('All notifications marked as read.', 'success');
    loadNotifications();
  } catch (err) {
    showToast(err.message, 'error');
  }
});

loadNotifications();
