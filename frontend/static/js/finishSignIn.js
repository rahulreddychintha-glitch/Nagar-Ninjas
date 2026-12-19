/* Nagar Ninjas — Complete Firebase Passwordless Email-Link Sign-In */
import {
  isSignInWithEmailLink,
  signInWithEmailLink,
  signOut,
} from 'https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js';
import { auth, EMAIL_FOR_SIGNIN_KEY } from './firebase-config.js';
import { apiFetch, showToast } from './api.js';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const statusBox = document.getElementById('finish-status-box');
const statusTitle = document.getElementById('finish-status-title');
const statusText = document.getElementById('finish-status-text');
const spinner = document.getElementById('finish-spinner');
const errEl = document.getElementById('finish-error');
const emailPromptForm = document.getElementById('confirm-email-form');
const emailPromptInput = document.getElementById('confirm-email-input');
const emailPromptBtn = document.getElementById('confirm-email-btn');
const backToLoginLink = document.getElementById('back-to-login');

function showError(message, showRetryLink = true) {
  spinner.style.display = 'none';
  statusBox.style.display = 'none';
  errEl.textContent = message;
  errEl.style.display = 'block';
  if (showRetryLink && backToLoginLink) {
    backToLoginLink.style.display = 'inline-flex';
  }
}

function showProgress(title, text) {
  errEl.style.display = 'none';
  statusBox.style.display = 'block';
  spinner.style.display = 'inline-block';
  statusTitle.textContent = title;
  statusText.textContent = text;
}

function friendlyFinishError(err) {
  const code = err?.code || '';
  switch (code) {
    case 'auth/invalid-action-code':
      return 'This sign-in link is invalid or has already been used. Please request a new link.';
    case 'auth/expired-action-code':
      return 'This sign-in link has expired. Please request a new sign-in link from the login page.';
    case 'auth/invalid-email':
      return 'The email address does not match this sign-in link. Please double-check and try again.';
    case 'auth/user-disabled':
      return 'This account has been disabled. Please contact Nagar Ninjas support.';
    case 'auth/network-request-failed':
      return 'Network error while verifying your link. Please check your connection and try again.';
    default:
      return err?.message || 'Unable to verify your sign-in link. Please request a new one.';
  }
}

async function completeSignIn(email) {
  const cleaned = (email || '').trim().toLowerCase();
  if (!EMAIL_RE.test(cleaned)) {
    showError('Please enter a valid email address.', false);
    if (emailPromptForm) emailPromptForm.style.display = 'block';
    return;
  }

  if (emailPromptForm) emailPromptForm.style.display = 'none';
  showProgress('Verifying your sign-in link…', 'Signing you into Nagar Ninjas securely.');

  try {
    const result = await signInWithEmailLink(auth, cleaned, window.location.href);
    // Clear temporary email from localStorage immediately after successful verification
    try {
      window.localStorage.removeItem(EMAIL_FOR_SIGNIN_KEY);
    } catch {
      // ignore storage errors
    }

    const idToken = await result.user.getIdToken();
    const res = await apiFetch('/api/auth/firebase/session', {
      method: 'POST',
      headers: { Authorization: `Bearer ${idToken}` },
      body: { remember_me: true },
    });

    showToast('Signed in successfully!', 'success');
    const role = res?.user?.role || 'citizen';
    const dest = ['admin', 'super_admin', 'moderator', 'government_authority'].includes(role)
      ? '/admin'
      : '/home';
    window.location.replace(dest);
  } catch (err) {
    // Ensure client auth isn't left half-authenticated if server rejected token
    try {
      await signOut(auth);
    } catch {
      // ignore sign-out error
    }
    showError(friendlyFinishError(err), true);
  }
}

(function init() {
  if (!isSignInWithEmailLink(auth, window.location.href)) {
    showError('This link is invalid or incomplete. Please request a new sign-in link from the login page.', true);
    return;
  }

  let storedEmail = '';
  try {
    storedEmail = window.localStorage.getItem(EMAIL_FOR_SIGNIN_KEY) || '';
  } catch {
    storedEmail = '';
  }

  if (storedEmail && EMAIL_RE.test(storedEmail)) {
    completeSignIn(storedEmail);
    return;
  }

  // Opened on another device or browser where localStorage does not contain the email
  spinner.style.display = 'none';
  statusTitle.textContent = 'Confirm your email address';
  statusText.textContent = 'You opened this sign-in link on a different device or browser. Enter the email address where you received the link to finish signing in.';
  if (emailPromptForm) {
    emailPromptForm.style.display = 'block';
    emailPromptInput.focus();
  }
})();

if (emailPromptForm) {
  emailPromptForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (emailPromptBtn) emailPromptBtn.disabled = true;
    await completeSignIn(emailPromptInput.value);
    if (emailPromptBtn) emailPromptBtn.disabled = false;
  });
}
