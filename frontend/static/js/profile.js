import { apiFetch, bandClass, escapeHtml, renderAvatar, showToast, statusClass, timeAgo } from './api.js';

const root = document.getElementById('profile-root');
const targetUsername = document.querySelector('[data-target-username]').dataset.targetUsername;
let profileData = null;
let activeTab = 'posts';

function renderGrid(items) {
  if (!items.length) {
    return '<div class="card empty-state"><i class="fa-regular fa-images"></i><p>No items in this tab yet.</p></div>';
  }
  return `<div class="explore-grid">${items.map((r) => {
    const img = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
    return `
      <a href="/reports/${r.id}" class="explore-tile">
        <img src="${escapeHtml(img)}" alt="${escapeHtml(r.title)}" loading="lazy" />
        <div class="explore-tile-overlay">
          <div class="flex items-center justify-between">
            <span class="${bandClass(r.ai_priority_band)}" style="font-size:10.5px;">AI ${r.ai_priority_score}%</span>
            ${r.video_path ? '<i class="fa-solid fa-clapperboard"></i>' : ''}
          </div>
          <div>
            <div style="font-weight:700;font-size:12.5px;">${escapeHtml(r.title)}</div>
            <div style="font-size:11px;opacity:0.85;">${escapeHtml(r.status)}</div>
          </div>
        </div>
      </a>`;
  }).join('')}</div>`;
}

function renderComplaintsTable(items) {
  if (!items.length) {
    return '<div class="card empty-state"><p>You have not submitted any complaints yet.</p><a href="/create" class="btn btn-primary mt-2">Submit First Report</a></div>';
  }
  return `
  <div class="card table-wrap">
    <table class="data-table">
      <thead>
        <tr>
          <th>Complaint ID</th>
          <th>Issue Title</th>
          <th>Submitted</th>
          <th>AI Priority</th>
          <th>Status</th>
          <th>Last Updated</th>
          <th>History</th>
        </tr>
      </thead>
      <tbody>
        ${items.map((r) => `
          <tr>
            <td><strong>${escapeHtml(r.complaint_code)}</strong></td>
            <td>${escapeHtml(r.title)}</td>
            <td class="hint">${timeAgo(r.created_at)}</td>
            <td><span class="${bandClass(r.ai_priority_band)}">${r.ai_priority_score}% ${escapeHtml(r.ai_priority_band)}</span></td>
            <td><span class="${statusClass(r.status)}">${escapeHtml(r.status)}</span></td>
            <td class="hint">${timeAgo(r.updated_at)}</td>
            <td><a href="/reports/${r.id}" class="btn btn-secondary btn-sm">Track</a></td>
          </tr>`).join('')}
      </tbody>
    </table>
  </div>`;
}

function renderProfile() {
  const { user, stats, is_self, is_following } = profileData;
  root.innerHTML = `
    <div class="card profile-header">
      <div class="avatar-ring">${renderAvatar(user, 'avatar-xl')}</div>
      <div style="flex:1;min-width:0;">
        <div class="flex items-center gap-3" style="flex-wrap:wrap;justify-content:inherit;">
          <h1 style="font-size:24px;">@${escapeHtml(user.username)}</h1>
          ${user.account_type === 'admin' ? '<span class="badge badge-status-Assigned"><i class="fa-solid fa-shield-halved"></i> Admin Team</span>' : ''}
          ${is_self
            ? '<button id="open-edit-btn" class="btn btn-secondary btn-sm" type="button"><i class="fa-solid fa-pen"></i> Edit Profile</button><a href="/settings" class="btn btn-ghost btn-sm"><i class="fa-solid fa-gear"></i></a>'
            : `<button id="profile-follow-btn" class="btn ${is_following ? 'btn-secondary' : 'btn-primary'} btn-sm" type="button">${is_following ? 'Following' : 'Follow'}</button><a href="/messages" class="btn btn-secondary btn-sm">Message</a>`
          }
        </div>
        <div class="profile-stats">
          <div><strong>${stats.total_reports}</strong> Reports</div>
          <div><strong>${stats.resolved}</strong> Resolved</div>
          <div><strong>${stats.pending}</strong> Active</div>
          <div><strong id="followers-count">${stats.followers}</strong> Followers</div>
          <div><strong>${stats.following}</strong> Following</div>
        </div>
        <div style="font-weight:700;">${escapeHtml(user.full_name)}</div>
        <div class="hint"><i class="fa-solid fa-location-dot"></i> ${escapeHtml(user.location)}</div>
        <p style="margin:6px 0 0;color:var(--text-secondary);">${escapeHtml(user.bio || '')}</p>
      </div>
    </div>

    <div class="profile-tabs" id="profile-tabs">
      <button class="tab-btn ${activeTab === 'posts' ? 'active' : ''}" data-tab="posts" type="button"><i class="fa-solid fa-grip"></i> Posts (${profileData.posts.length})</button>
      <button class="tab-btn ${activeTab === 'reels' ? 'active' : ''}" data-tab="reels" type="button"><i class="fa-solid fa-clapperboard"></i> Reels (${profileData.reels.length})</button>
      ${is_self ? `<button class="tab-btn ${activeTab === 'saved' ? 'active' : ''}" data-tab="saved" type="button"><i class="fa-regular fa-bookmark"></i> Saved (${profileData.saved.length})</button>` : ''}
      ${is_self ? `<button class="tab-btn ${activeTab === 'complaints' ? 'active' : ''}" data-tab="complaints" type="button"><i class="fa-solid fa-list-check"></i> My Complaints (${profileData.complaints.length})</button>` : ''}
    </div>

    <div id="profile-tab-content"></div>`;

  renderTabContent();

  document.querySelectorAll('#profile-tabs .tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTab = btn.dataset.tab;
      document.querySelectorAll('#profile-tabs .tab-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      renderTabContent();
    });
  });

  const editBtn = document.getElementById('open-edit-btn');
  if (editBtn) {
    editBtn.addEventListener('click', () => {
      document.getElementById('ep-full-name').value = user.full_name;
      document.getElementById('ep-location').value = user.location;
      document.getElementById('ep-bio').value = user.bio || '';
      document.getElementById('edit-profile-modal').classList.remove('hidden');
    });
  }

  const followBtn = document.getElementById('profile-follow-btn');
  if (followBtn) {
    followBtn.addEventListener('click', async () => {
      const res = await apiFetch(`/api/users/${user.id}/follow`, { method: 'POST' });
      followBtn.textContent = res.following ? 'Following' : 'Follow';
      followBtn.className = `btn ${res.following ? 'btn-secondary' : 'btn-primary'} btn-sm`;
      document.getElementById('followers-count').textContent = res.followers_count;
    });
  }
}

function renderTabContent() {
  const wrap = document.getElementById('profile-tab-content');
  if (activeTab === 'posts') wrap.innerHTML = renderGrid(profileData.posts);
  else if (activeTab === 'reels') wrap.innerHTML = renderGrid(profileData.reels);
  else if (activeTab === 'saved') wrap.innerHTML = renderGrid(profileData.saved);
  else if (activeTab === 'complaints') wrap.innerHTML = renderComplaintsTable(profileData.complaints);
}

async function loadProfile() {
  try {
    profileData = await apiFetch(`/api/users/${encodeURIComponent(targetUsername)}/profile`);
    renderProfile();
  } catch (err) {
    root.innerHTML = `<div class="card empty-state"><p>${escapeHtml(err.message)}</p></div>`;
  }
}

document.getElementById('close-edit-modal').addEventListener('click', () => {
  document.getElementById('edit-profile-modal').classList.add('hidden');
});

document.getElementById('edit-profile-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData();
  fd.append('full_name', document.getElementById('ep-full-name').value.trim());
  fd.append('location', document.getElementById('ep-location').value.trim());
  fd.append('bio', document.getElementById('ep-bio').value.trim());
  const avt = document.getElementById('ep-avatar').files[0];
  if (avt) fd.append('profile_picture', avt);

  try {
    await apiFetch('/api/profile/update', { method: 'POST', body: fd });
    document.getElementById('edit-profile-modal').classList.add('hidden');
    showToast('Profile updated!', 'success');
    loadProfile();
  } catch (err) {
    showToast(err.message, 'error');
  }
});

loadProfile();
