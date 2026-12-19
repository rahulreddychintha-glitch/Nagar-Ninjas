import {
  apiFetch, bandClass, escapeHtml, renderAvatar, shareReport,
  showToast, statusClass, timeAgo,
} from './api.js';

let currentCategory = 'All';
let currentSort = 'latest';

const feedContainer = document.getElementById('feed-container');
const feedCountLabel = document.getElementById('feed-count-label');

function buildRecordCard(r) {
  const img = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
  const isAnon = r.author.username === 'anonymous_citizen';
  const effBand = r.effective_priority_band || r.ai_priority_band;
  const deptLabel = r.assigned_department ? r.assigned_department : 'Unassigned';
  const affectedLabel = r.people_affected ? `${r.people_affected}` : 'Not specified';

  const mediaHtml = r.video_path
    ? `<video src="${escapeHtml(r.video_path)}" poster="${escapeHtml(img)}" muted loop playsinline preload="metadata" aria-label="${escapeHtml(r.title)}"></video>
       <span class="media-type-tag">Video evidence</span>`
    : `<img src="${escapeHtml(img)}" alt="${escapeHtml(r.title)}" loading="lazy" />`;

  const reporterHtml = isAnon
    ? `<span class="record-reporter"><i class="fa-solid fa-user-secret" aria-hidden="true"></i> Anonymous Citizen</span>`
    : `<a href="/profile/${encodeURIComponent(r.author.username)}" class="record-reporter">
         <strong>@${escapeHtml(r.author.username)}</strong>
         ${r.author.is_verified_demo ? '<span class="verified-mark" title="Verified contributor">Verified</span>' : ''}
       </a>`;

  return `
  <article class="record-card" data-report-id="${r.id}">
    <header class="record-head">
      <div class="record-head-left">
        <span class="record-code">${escapeHtml(r.complaint_code)}</span>
        <span class="badge badge-cat">${escapeHtml(r.category)}</span>
        ${r.is_demo ? '<span class="badge badge-demo">DEMO</span>' : ''}
      </div>
      <span class="${statusClass(r.status)}" title="Official authority status">${escapeHtml(r.status)}</span>
    </header>

    <div class="record-content">
      <h2 class="record-title">
        <a href="/reports/${r.id}">${escapeHtml(r.title)}</a>
      </h2>
      <div class="record-byline">
        ${reporterHtml}
        <span aria-hidden="true">&middot;</span>
        <span>${escapeHtml(r.location)}${r.exact_location_protected ? ' (approx.)' : ''}</span>
        <span aria-hidden="true">&middot;</span>
        <span>${timeAgo(r.created_at)}</span>
      </div>
      <p class="record-desc">${escapeHtml(r.description)}</p>
    </div>

    <a href="/reports/${r.id}" class="record-media" aria-label="Open report ${escapeHtml(r.complaint_code)}">
      ${mediaHtml}
    </a>

    <dl class="record-meta-grid">
      <div>
        <dt>AI Triage Estimate</dt>
        <dd>
          <span class="${bandClass(effBand)}">${escapeHtml(effBand)}</span>
          <span class="record-score">${r.ai_priority_score}/100${r.ai_override_band ? ' &middot; Reviewed' : ''}</span>
        </dd>
      </div>
      <div>
        <dt>Assigned Authority</dt>
        <dd>${escapeHtml(deptLabel)}</dd>
      </div>
      <div>
        <dt>Reported Impact</dt>
        <dd style="text-transform:capitalize;">${escapeHtml(affectedLabel)}${r.duration_days ? ` &middot; ${r.duration_days}d open` : ''}</dd>
      </div>
    </dl>

    <footer class="record-footer">
      <div class="record-actions">
        <button class="rec-action ${r.liked ? 'liked' : ''}" data-like-btn="${r.id}" type="button" aria-pressed="${r.liked ? 'true' : 'false'}">
          <i class="${r.liked ? 'fa-solid' : 'fa-regular'} fa-heart" aria-hidden="true"></i>
          <span data-likes-count="${r.id}">${r.likes_count}</span>
        </button>
        <a class="rec-action" href="/reports/${r.id}#comments">
          <i class="fa-regular fa-comment" aria-hidden="true"></i>
          <span>${r.comments_count}</span>
        </a>
        <button class="rec-action" data-share-btn="${r.id}" data-share-title="${escapeHtml(r.title)}" type="button" aria-label="Share link">
          <i class="fa-regular fa-share-from-square" aria-hidden="true"></i>
          <span>Share</span>
        </button>
        <button class="rec-action ${r.saved ? 'saved' : ''}" data-save-btn="${r.id}" type="button" aria-pressed="${r.saved ? 'true' : 'false'}">
          <i class="${r.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark" aria-hidden="true"></i>
          <span>${r.saved ? 'Saved' : 'Save'}</span>
        </button>
      </div>
      <a href="/reports/${r.id}" class="record-detail-link">View record &amp; timeline &rarr;</a>
    </footer>
  </article>`;
}

async function loadFeed() {
  feedContainer.innerHTML = '<div class="card empty-state"><i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i><p>Loading records...</p></div>';
  const params = new URLSearchParams({ sort: currentSort, category: currentCategory });
  try {
    const data = await apiFetch(`/api/reports?${params}`);
    if (feedCountLabel) {
      feedCountLabel.textContent = `${data.reports.length} ${data.reports.length === 1 ? 'record' : 'records'}`;
    }
    if (!data.reports.length) {
      feedContainer.innerHTML = '<div class="card empty-state"><i class="fa-regular fa-folder-open" aria-hidden="true"></i><h3>No matching records</h3><p class="hint">Adjust the category filter or submit a new civic issue report.</p></div>';
      return;
    }
    feedContainer.innerHTML = data.reports.map(buildRecordCard).join('');
    bindCardEvents();
  } catch (err) {
    feedContainer.innerHTML = `<div class="card empty-state"><p>${escapeHtml(err.message)}</p></div>`;
  }
}

function bindCardEvents() {
  document.querySelectorAll('[data-like-btn]').forEach((btn) => {
    btn.addEventListener('click', () => handleLike(btn.dataset.likeBtn));
  });

  document.querySelectorAll('.record-media video').forEach((vid) => {
    vid.addEventListener('mouseenter', () => vid.play().catch(() => {}));
    vid.addEventListener('mouseleave', () => vid.pause());
  });

  document.querySelectorAll('[data-save-btn]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.saveBtn;
      try {
        const res = await apiFetch(`/api/reports/${id}/save`, { method: 'POST' });
        btn.classList.toggle('saved', res.saved);
        btn.setAttribute('aria-pressed', String(res.saved));
        btn.innerHTML = `<i class="${res.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark" aria-hidden="true"></i><span>${res.saved ? 'Saved' : 'Save'}</span>`;
        showToast(res.saved ? 'Record bookmarked.' : 'Bookmark removed.', 'info');
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  });

  document.querySelectorAll('[data-share-btn]').forEach((btn) => {
    btn.addEventListener('click', () => shareReport(btn.dataset.shareBtn, btn.dataset.shareTitle));
  });
}

async function handleLike(id) {
  try {
    const res = await apiFetch(`/api/reports/${id}/like`, { method: 'POST' });
    const btn = document.querySelector(`[data-like-btn="${id}"]`);
    const countEl = document.querySelector(`[data-likes-count="${id}"]`);
    if (btn) {
      btn.classList.toggle('liked', res.liked);
      btn.setAttribute('aria-pressed', String(res.liked));
      const icon = btn.querySelector('i');
      if (icon) icon.className = `${res.liked ? 'fa-solid' : 'fa-regular'} fa-heart`;
    }
    if (countEl) countEl.textContent = String(res.likes_count);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

async function loadAside() {
  try {
    const [tr, sg] = await Promise.all([
      apiFetch('/api/reports?sort=critical&limit=4'),
      apiFetch('/api/users/suggested'),
    ]);
    const trEl = document.getElementById('trending-aside');
    trEl.innerHTML = tr.reports.map((r) => `
      <a class="trending-row" href="/reports/${r.id}">
        <div class="flex items-center justify-between gap-2">
          <span style="font-size:12px;font-weight:600;color:var(--navy);">${escapeHtml(r.complaint_code)}</span>
          <span class="${bandClass(r.effective_priority_band || r.ai_priority_band)}" style="font-size:10.5px;">${r.ai_priority_score}</span>
        </div>
        <div style="font-size:13px;color:var(--text);margin-top:3px;line-height:1.35;">${escapeHtml(r.title)}</div>
        <div class="hint" style="font-size:11.5px;margin-top:2px;">${escapeHtml(r.category)} &middot; ${escapeHtml(r.location)}</div>
      </a>`).join('');

    const sgEl = document.getElementById('suggested-aside');
    sgEl.innerHTML = sg.users.slice(0, 4).map((u) => `
      <div class="suggested-row">
        <a href="/profile/${encodeURIComponent(u.username)}">${renderAvatar(u, 'avatar-sm')}</a>
        <a href="/profile/${encodeURIComponent(u.username)}" class="suggested-info">
          <strong>@${escapeHtml(u.username)}</strong>
          <span>${escapeHtml(u.location.split(',')[0])} &middot; ${u.report_count} filed</span>
        </a>
        <button class="btn btn-secondary btn-sm" data-follow-user="${u.id}" style="min-height:30px;padding:4px 10px;font-size:12px;">
          ${u.following ? 'Following' : 'Follow'}
        </button>
      </div>`).join('');

    sgEl.querySelectorAll('[data-follow-user]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          const res = await apiFetch(`/api/users/${btn.dataset.followUser}/follow`, { method: 'POST' });
          btn.textContent = res.following ? 'Following' : 'Follow';
        } catch (err) {
          showToast(err.message, 'error');
        }
      });
    });
  } catch {
    // non-fatal sidebar error
  }
}

document.querySelectorAll('#category-stories .cat-tab').forEach((tab) => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('#category-stories .cat-tab').forEach((t) => {
      t.classList.remove('active');
      t.setAttribute('aria-selected', 'false');
    });
    tab.classList.add('active');
    tab.setAttribute('aria-selected', 'true');
    currentCategory = tab.dataset.category;
    loadFeed();
  });
});

document.querySelectorAll('#feed-sort-chips .seg-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#feed-sort-chips .seg-btn').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    currentSort = btn.dataset.sort;
    loadFeed();
  });
});

loadFeed();
loadAside();
