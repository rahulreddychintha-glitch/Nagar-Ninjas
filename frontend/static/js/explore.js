import { apiFetch, bandClass, escapeHtml, renderAvatar } from './api.js';

let activeCategory = 'All';

const qInput = document.getElementById('explore-q');
const locInput = document.getElementById('explore-loc');
const sortSelect = document.getElementById('explore-sort');
const gridEl = document.getElementById('explore-grid');
const repsEl = document.getElementById('reps-grid');
const usersEl = document.getElementById('users-grid');

async function loadExplore() {
  const q = qInput.value.trim();
  const loc = locInput.value.trim();
  const sort = sortSelect.value;

  const params = new URLSearchParams({ sort, category: activeCategory });
  if (q) params.set('q', q);
  if (loc) params.set('location', loc);

  try {
    const [repData, srchData, repsData] = await Promise.all([
      apiFetch(`/api/reports?${params}`),
      q ? apiFetch(`/api/search?q=${encodeURIComponent(q)}`) : apiFetch('/api/users/suggested'),
      apiFetch(`/api/representatives?q=${encodeURIComponent(q)}&location=${encodeURIComponent(loc)}`),
    ]);

    if (!repData.reports.length) {
      gridEl.innerHTML = '<div class="empty-state" style="grid-column:1/-1;"><i class="fa-regular fa-compass"></i><p>No matching reports found.</p></div>';
    } else {
      gridEl.innerHTML = repData.reports.map((r) => {
        const img = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
        return `
          <a href="/reports/${r.id}" class="explore-tile">
            <img src="${escapeHtml(img)}" alt="${escapeHtml(r.title)}" loading="lazy" />
            <div class="explore-tile-overlay">
              <div class="flex items-center justify-between gap-2">
                <span class="${bandClass(r.ai_priority_band)}" style="font-size:10.5px;">AI ${r.ai_priority_score}%</span>
                ${r.video_path ? '<span style="font-size:12px;"><i class="fa-solid fa-clapperboard"></i></span>' : ''}
              </div>
              <div>
                <div style="font-weight:700;font-size:13px;line-height:1.25;">${escapeHtml(r.title)}</div>
                <div style="font-size:11px;opacity:0.86;margin-top:3px;">${escapeHtml(r.location)} &bull; ${escapeHtml(r.status)}</div>
              </div>
            </div>
          </a>`;
      }).join('');
    }

    const reps = repsData.representatives || [];
    repsEl.innerHTML = reps.length ? reps.map((rep) => `
      <div class="card" style="padding:16px;">
        <div class="flex items-center justify-between mb-2">
          <span class="badge badge-demo">SAMPLE</span>
          <span class="hint" style="font-size:11px;">${escapeHtml(rep.ward)}</span>
        </div>
        <h3 style="font-size:15.5px;">${escapeHtml(rep.name)}</h3>
        <div class="hint" style="color:var(--brand);font-weight:600;margin-bottom:6px;">${escapeHtml(rep.role)}</div>
        <div class="hint"><i class="fa-solid fa-building"></i> ${escapeHtml(rep.department)}</div>
        <div class="hint mt-2"><i class="fa-solid fa-location-dot"></i> ${escapeHtml(rep.location)}</div>
        <div class="hint mt-2"><i class="fa-regular fa-envelope"></i> ${escapeHtml(rep.contact_email)}</div>
        <div class="hint mt-2"><i class="fa-regular fa-clock"></i> ${escapeHtml(rep.office_hours)}</div>
      </div>`).join('') : '<div class="empty-state"><p>No matching representatives.</p></div>';

    const users = srchData.users || [];
    usersEl.innerHTML = users.length ? users.map((u) => `
      <a href="/profile/${encodeURIComponent(u.username)}" class="card flex items-center gap-3" style="padding:14px;">
        ${renderAvatar(u, 'avatar-lg')}
        <div style="min-width:0;">
          <strong style="display:block;">${escapeHtml(u.full_name)}</strong>
          <span class="hint">@${escapeHtml(u.username)}</span>
          <div class="hint"><i class="fa-solid fa-location-dot"></i> ${escapeHtml(u.location)}</div>
        </div>
      </a>`).join('') : '<div class="empty-state"><p>No matching citizens found.</p></div>';
  } catch (err) {
    gridEl.innerHTML = `<div class="empty-state"><p>${escapeHtml(err.message)}</p></div>`;
  }
}

document.getElementById('explore-search-btn').addEventListener('click', loadExplore);
qInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadExplore(); });
sortSelect.addEventListener('change', loadExplore);

document.querySelectorAll('#explore-cats .filter-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#explore-cats .filter-chip').forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');
    activeCategory = chip.dataset.category;
    loadExplore();
  });
});

document.querySelectorAll('.profile-tabs .tab-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.profile-tabs .tab-btn').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    const tab = btn.dataset.tab;
    document.getElementById('tab-reports').classList.toggle('hidden', tab !== 'reports');
    document.getElementById('tab-reps').classList.toggle('hidden', tab !== 'reps');
    document.getElementById('tab-users').classList.toggle('hidden', tab !== 'users');
  });
});

loadExplore();
