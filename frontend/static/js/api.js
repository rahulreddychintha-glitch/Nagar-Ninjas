/* Nagar Ninjas — Shared API, Formatting & Safety Utilities */

export function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function getCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

export async function apiFetch(url, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const headers = { ...(options.headers || {}) };
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    const token = getCsrfToken();
    if (token && !headers['X-CSRF-Token']) {
      headers['X-CSRF-Token'] = token;
    }
  }
  const opts = { credentials: 'same-origin', ...options, headers };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === 'object') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(url, opts);
  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (!res.ok) {
    const err = new Error(data.error || `Request failed (${res.status})`);
    err.status = res.status;
    err.code = data.code || '';
    const headerRetry = parseInt(res.headers.get('Retry-After') || '', 10);
    const bodyRetry = parseInt(data.retry_after ?? '', 10);
    err.retryAfter = Number.isFinite(bodyRetry) && bodyRetry > 0
      ? bodyRetry
      : (Number.isFinite(headerRetry) && headerRetry > 0 ? headerRetry : null);
    err.data = data;
    throw err;
  }
  return data;
}

export function showToast(message, type = 'info') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  const icon = type === 'success' ? 'fa-circle-check' : type === 'error' ? 'fa-circle-exclamation' : 'fa-bolt';
  el.innerHTML = `<i class="fa-solid ${icon}"></i><span>${escapeHtml(message)}</span>`;
  root.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(-6px)';
    setTimeout(() => el.remove(), 220);
  }, 3200);
}

export function timeAgo(iso) {
  if (!iso) return '';
  const diff = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 604800) return `${Math.floor(diff / 86400)}d ago`;
  return new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

export function statusClass(status) {
  return `badge badge-status badge-status-${String(status || 'Pending').replace(/\s+/g, '-')}`;
}

export function bandClass(band) {
  return `badge badge-${String(band || 'Low').toLowerCase()}`;
}

export function renderAvatar(user, sizeClass = '') {
  if (user?.username === 'anonymous_citizen') {
    return `<div class="avatar avatar-anon ${sizeClass}" aria-hidden="true" title="Anonymous Citizen"><i class="fa-solid fa-user-secret"></i></div>`;
  }
  const pic = user?.profile_picture;
  const name = user?.full_name || user?.username || 'NN';
  const initials = name.split(/\s+/).slice(0, 2).map((w) => w[0] || '').join('').toUpperCase() || 'NN';
  if (pic) {
    return `<img class="avatar ${sizeClass}" src="${escapeHtml(pic)}" alt="${escapeHtml(name)}" />`;
  }
  return `<div class="avatar ${sizeClass}" aria-hidden="true">${escapeHtml(initials)}</div>`;
}

export async function shareReport(reportId, title) {
  const shareUrl = `${window.location.origin}/reports/${reportId}`;
  try {
    if (navigator.share) {
      await navigator.share({ title: `Nagar Ninjas — ${title}`, url: shareUrl });
      return;
    }
  } catch {
    // Fallback to clipboard
  }
  try {
    await navigator.clipboard.writeText(shareUrl);
    showToast('Report link copied to clipboard!', 'success');
  } catch {
    showToast(shareUrl, 'info');
  }
}

/* Browser LocalStorage helper — strictly for UI preferences (never shared DB) */
export const LocalPrefs = {
  get(key, fallback = null) {
    try {
      const val = localStorage.getItem(`nn_pref_${key}`);
      return val ? JSON.parse(val) : fallback;
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(`nn_pref_${key}`, JSON.stringify(value));
    } catch {
      // ignore storage quota errors
    }
  },
};
