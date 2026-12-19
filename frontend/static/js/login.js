/* Nagar Ninjas — Passwordless Email-Link Sign-In (Firebase Auth) */
import { sendSignInLinkToEmail } from 'https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js';
import { auth, EMAIL_FOR_SIGNIN_KEY } from './firebase-config.js';
import { showToast } from './api.js';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const magicForm = document.getElementById('firebase-magic-form');
const emailInput = document.getElementById('magic-email');
const sendBtn = document.getElementById('magic-send-btn');
const msgEl = document.getElementById('magic-status');
const errEl = document.getElementById('magic-error');

let isSending = false;
let cooldownTimer = null;

function setLoading(loading) {
  sendBtn.disabled = loading;
  if (loading) {
    sendBtn.setAttribute('aria-busy', 'true');
    sendBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true" style="margin-right:8px;"></i>Sending link...';
  } else {
    sendBtn.removeAttribute('aria-busy');
    sendBtn.textContent = 'Send sign-in link';
  }
}

function startCooldown(seconds = 60) {
  let remaining = Math.max(1, Math.ceil(seconds));
  sendBtn.disabled = true;
  sendBtn.removeAttribute('aria-busy');
  sendBtn.textContent = `Resend link in ${remaining}s`;
  if (cooldownTimer) clearInterval(cooldownTimer);
  cooldownTimer = setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) {
      clearInterval(cooldownTimer);
      cooldownTimer = null;
      sendBtn.disabled = false;
      sendBtn.textContent = 'Send sign-in link';
    } else {
      sendBtn.textContent = `Resend link in ${remaining}s`;
    }
  }, 1000);
}

function friendlyFirebaseError(err) {
  const code = err?.code || '';
  switch (code) {
    case 'auth/invalid-email':
      return 'Please enter a valid email address.';
    case 'auth/too-many-requests':
      return 'Too many link requests right now. Please wait a few minutes and try again.';
    case 'auth/operation-not-allowed':
      return 'Email link sign-in is not enabled in Firebase Console yet. Enable Email Link under Authentication → Sign-in method.';
    case 'auth/unauthorized-continue-uri':
      return 'This domain is not authorized in Firebase Console. Add your domain under Authentication → Settings → Authorized domains.';
    case 'auth/network-request-failed':
      return 'Network error while contacting Firebase. Please check your connection and try again.';
    default:
      return err?.message || 'Unable to send sign-in link. Please try again.';
  }
}

if (magicForm && emailInput && sendBtn) {
  magicForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (isSending || cooldownTimer) return;

    errEl.textContent = '';
    msgEl.style.display = 'none';
    msgEl.textContent = '';

    const email = emailInput.value.trim().toLowerCase();
    if (!EMAIL_RE.test(email)) {
      errEl.textContent = 'Please enter a valid email address.';
      emailInput.focus();
      return;
    }

    const actionCodeSettings = {
      url: `${window.location.origin}/finish-sign-in`,
      handleCodeInApp: true,
    };

    isSending = true;
    setLoading(true);
    try {
      await sendSignInLinkToEmail(auth, email, actionCodeSettings);
      try {
        window.localStorage.setItem(EMAIL_FOR_SIGNIN_KEY, email);
      } catch {
        // Ignore storage errors (user can re-enter email on finish-sign-in)
      }
      msgEl.style.display = 'block';
      msgEl.textContent = `A secure sign-in link has been sent to ${email}. Open your inbox (and spam folder) and click the link to continue.`;
      showToast('Sign-in link sent! Check your email.', 'success');
      startCooldown(60);
    } catch (err) {
      errEl.textContent = friendlyFirebaseError(err);
      if (err?.code === 'auth/too-many-requests') {
        startCooldown(60);
      } else {
        setLoading(false);
      }
    } finally {
      isSending = false;
    }
  });
}
