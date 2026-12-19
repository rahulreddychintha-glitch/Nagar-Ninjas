import { apiFetch, LocalPrefs, showToast } from './api.js';

// Load LocalStorage & server preferences
document.getElementById('pref-mute-reels').checked = LocalPrefs.get('mute_reels', true);
const nPrefs = window.NN_USER?.notification_prefs || {};
const pPrefs = window.NN_USER?.privacy_prefs || {};
if (nPrefs.status_updates === false) document.getElementById('pref-status').checked = false;
if (nPrefs.comments === false) document.getElementById('pref-comments').checked = false;
if (nPrefs.likes === false) document.getElementById('pref-likes').checked = false;
if (nPrefs.messages === false) document.getElementById('pref-messages').checked = false;
if (pPrefs.public_profile === false) document.getElementById('pref-public-profile').checked = false;
if (pPrefs.show_location === false) document.getElementById('pref-show-loc').checked = false;
if (pPrefs.allow_messages === false) document.getElementById('pref-allow-msg').checked = false;

document.getElementById('settings-profile-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    await apiFetch('/api/profile/update', {
      method: 'POST',
      body: {
        full_name: document.getElementById('sp-name').value.trim(),
        location: document.getElementById('sp-location').value.trim(),
        bio: document.getElementById('sp-bio').value.trim(),
      },
    });
    showToast('Profile details saved!', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  }
});

document.getElementById('settings-password-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    const res = await apiFetch('/api/auth/change-password', {
      method: 'POST',
      body: {
        current_password: document.getElementById('pw-current').value,
        new_password: document.getElementById('pw-new').value,
      },
    });
    document.getElementById('settings-password-form').reset();
    showToast(res.message, 'success');
  } catch (err) {
    showToast(err.message, 'error');
  }
});

document.getElementById('save-prefs-btn').addEventListener('click', async () => {
  const notification_prefs = {
    status_updates: document.getElementById('pref-status').checked,
    comments: document.getElementById('pref-comments').checked,
    likes: document.getElementById('pref-likes').checked,
    messages: document.getElementById('pref-messages').checked,
  };
  const privacy_prefs = {
    public_profile: document.getElementById('pref-public-profile').checked,
    show_location: document.getElementById('pref-show-loc').checked,
    allow_messages: document.getElementById('pref-allow-msg').checked,
  };
  LocalPrefs.set('mute_reels', document.getElementById('pref-mute-reels').checked);
  try {
    await apiFetch('/api/profile/update', {
      method: 'POST',
      body: { notification_prefs, privacy_prefs },
    });
    showToast('Privacy & notification preferences saved!', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  }
});

document.getElementById('export-data-btn').addEventListener('click', async () => {
  try {
    const data = await apiFetch('/api/account/export');
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `nagar-ninjas-data-${window.NN_USER?.username || 'account'}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('Your data export has been downloaded.', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  }
});

const delBox = document.getElementById('delete-confirm-box');
document.getElementById('delete-account-btn').addEventListener('click', () => {
  delBox.classList.remove('hidden');
});
document.getElementById('cancel-delete-btn').addEventListener('click', () => {
  delBox.classList.add('hidden');
  document.getElementById('delete-pw-input').value = '';
});
document.getElementById('confirm-delete-btn').addEventListener('click', async () => {
  const password = document.getElementById('delete-pw-input').value;
  if (!password) {
    showToast('Please enter your password to confirm deletion.', 'error');
    return;
  }
  try {
    const res = await apiFetch('/api/account/delete', {
      method: 'POST',
      body: { password },
    });
    showToast(res.message, 'success');
    setTimeout(() => { window.location.href = '/login'; }, 800);
  } catch (err) {
    showToast(err.message, 'error');
  }
});
