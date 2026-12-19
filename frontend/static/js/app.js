import { apiFetch, showToast } from './api.js';

let navPollTimer = null;
let navFetchInFlight = false;

async function refreshNavBadges() {
  if (!window.NN_USER || navFetchInFlight) return;
  const notifBadge = document.getElementById('nav-notif-badge');
  const msgBadge = document.getElementById('nav-msg-badge');
  if (!notifBadge && !msgBadge) return;
  navFetchInFlight = true;
  try {
    const res = await fetch('/api/nav/counts', { credentials: 'same-origin' });
    if (res.status === 401) {
      // Session expired or missing — stop polling instead of repeating 401s
      if (navPollTimer) {
        clearInterval(navPollTimer);
        navPollTimer = null;
      }
      return;
    }
    if (!res.ok) return;
    const counts = await res.json();
    if (notifBadge) {
      notifBadge.textContent = counts.unread_notifications;
      notifBadge.classList.toggle('hidden', counts.unread_notifications <= 0);
    }
    if (msgBadge) {
      msgBadge.textContent = counts.unread_messages;
      msgBadge.classList.toggle('hidden', counts.unread_messages <= 0);
    }
  } catch {
    // Ignore transient network errors
  } finally {
    navFetchInFlight = false;
  }
}

document.querySelectorAll('[data-logout-btn]').forEach((btn) => {
  btn.addEventListener('click', async (e) => {
    e.preventDefault();
    try {
      try {
        const [{ signOut }, { auth, EMAIL_FOR_SIGNIN_KEY }] = await Promise.all([
          import('https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js'),
          import('./firebase-config.js'),
        ]);
        window.localStorage.removeItem(EMAIL_FOR_SIGNIN_KEY);
        await signOut(auth);
      } catch {
        // Safe fallback if user signed in with Supabase or Firebase SDK is unreachable
      }
      await apiFetch('/api/auth/logout', { method: 'POST' });
      window.location.href = '/login';
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
});

// Mobile drawer navigation
const drawer = document.getElementById('mobile-drawer');
const drawerBackdrop = document.getElementById('mobile-drawer-backdrop');
const drawerOpenBtn = document.getElementById('mobile-drawer-open');
const drawerCloseBtn = document.getElementById('mobile-drawer-close');

function setDrawerOpen(open) {
  if (!drawer || !drawerBackdrop) return;
  drawer.classList.toggle('hidden', !open);
  drawerBackdrop.classList.toggle('hidden', !open);
  if (drawerOpenBtn) drawerOpenBtn.setAttribute('aria-expanded', String(open));
}

if (drawerOpenBtn) drawerOpenBtn.addEventListener('click', () => setDrawerOpen(true));
if (drawerCloseBtn) drawerCloseBtn.addEventListener('click', () => setDrawerOpen(false));
if (drawerBackdrop) drawerBackdrop.addEventListener('click', () => setDrawerOpen(false));
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') setDrawerOpen(false);
});

if (window.NN_USER) {
  refreshNavBadges();
  navPollTimer = setInterval(refreshNavBadges, 20000);
}
