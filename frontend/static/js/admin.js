import { apiFetch, bandClass, escapeHtml, showToast, statusClass, timeAgo } from './api.js';

let catChart = null;
let locChart = null;
let loadedReports = [];

async function loadAnalytics() {
  const data = await apiFetch('/api/admin/analytics');
  document.getElementById('kpi-total').textContent = data.total_analyzed;
  document.getElementById('kpi-critical').textContent = data.bands.Critical || 0;
  document.getElementById('kpi-high').textContent = data.bands.High || 0;
  document.getElementById('kpi-medium').textContent = data.bands.Medium || 0;
  document.getElementById('kpi-low').textContent = data.bands.Low || 0;
  document.getElementById('kpi-avg').textContent = `${data.average_priority}%`;

  if (typeof Chart !== 'undefined') {
    const catCtx = document.getElementById('chart-categories');
    if (catChart) catChart.destroy();
    catChart = new Chart(catCtx, {
      type: 'bar',
      data: {
        labels: Object.keys(data.categories || {}),
        datasets: [{
          label: 'Reports',
          data: Object.values(data.categories || {}),
          backgroundColor: ['#0f766e', '#2563eb', '#f59e0b', '#dc2626', '#16a34a', '#7c3aed', '#64748b'],
          borderRadius: 6,
        }],
      },
      options: { plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { stepSize: 1 } } } },
    });

    const locCtx = document.getElementById('chart-locations');
    if (locChart) locChart.destroy();
    locChart = new Chart(locCtx, {
      type: 'doughnut',
      data: {
        labels: Object.keys(data.locations || {}),
        datasets: [{
          data: Object.values(data.locations || {}),
          backgroundColor: ['#0d9488', '#4f46e5', '#f97316', '#e11d48', '#0284c7', '#65a30d', '#9333ea', '#64748b'],
        }],
      },
      options: { plugins: { legend: { position: 'right' } } },
    });
  }
}

async function loadReports() {
  const params = new URLSearchParams({
    sort: document.getElementById('adm-sort').value,
    band: document.getElementById('adm-band').value,
    category: document.getElementById('adm-cat').value,
    q: document.getElementById('adm-q').value.trim(),
  });
  const data = await apiFetch(`/api/admin/reports?${params}`);
  loadedReports = data.reports || [];
  const tbody = document.getElementById('admin-reports-tbody');
  if (!loadedReports.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted" style="text-align:center;padding:24px;">No complaints match these filters.</td></tr>';
    return;
  }

  tbody.innerHTML = loadedReports.map((r) => `
    <tr>
      <td>
        <strong>${escapeHtml(r.complaint_code)}</strong>
        ${r.is_demo ? '<div><span class="badge badge-demo">DEMO</span></div>' : ''}
        ${r.is_hidden ? '<div><span class="badge badge-critical">HIDDEN</span></div>' : ''}
      </td>
      <td>
        <div style="font-weight:700;">${escapeHtml(r.title)}</div>
        <div class="hint">@${escapeHtml(r.author.username)} &bull; ${timeAgo(r.created_at)}</div>
      </td>
      <td>
        <div>${escapeHtml(r.category)}</div>
        <div class="hint">${escapeHtml(r.location)}</div>
      </td>
      <td><span class="${bandClass(r.ai_priority_band)}">${r.ai_priority_score}% ${escapeHtml(r.ai_priority_band)}</span></td>
      <td><span class="${statusClass(r.status)}">${escapeHtml(r.status)}</span></td>
      <td class="hint">${escapeHtml(r.assigned_department || 'Unassigned')}</td>
      <td><button type="button" class="btn btn-primary btn-sm" data-review-id="${r.id}">Review</button></td>
    </tr>`).join('');

  tbody.querySelectorAll('[data-review-id]').forEach((btn) => {
    btn.addEventListener('click', () => openReviewModal(Number(btn.dataset.reviewId)));
  });
}

function openReviewModal(id) {
  const r = loadedReports.find((x) => x.id === id);
  if (!r) return;
  document.getElementById('am-id').value = r.id;
  document.getElementById('am-code').textContent = `${r.complaint_code} • @${r.author.username}`;
  document.getElementById('am-title').textContent = r.title;
  document.getElementById('am-status').value = r.status;
  document.getElementById('am-dept').value = r.assigned_department || '';
  document.getElementById('am-remarks').value = '';
  document.getElementById('am-resolution').value = r.resolution_info || '';
  document.getElementById('am-notes').value = r.internal_notes || '';
  document.getElementById('am-hidden').checked = Boolean(r.is_hidden);

  const img = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
  document.getElementById('am-evidence').innerHTML = r.video_path
    ? `<video src="${escapeHtml(r.video_path)}" poster="${escapeHtml(img)}" controls style="width:100%;max-height:220px;border-radius:10px;background:#090d16;"></video>`
    : `<img src="${escapeHtml(img)}" style="width:100%;max-height:220px;object-fit:cover;border-radius:10px;" />`;

  const ai = r.ai_analysis || {};
  document.getElementById('am-ai-box').innerHTML = `
    <div class="flex items-center justify-between mb-2">
      <strong><i class="fa-solid fa-brain" style="color:var(--navy);"></i> AI Urgency Estimate (For Triage)</strong>
      <span class="${bandClass(r.ai_priority_band)}">${r.ai_priority_score}% ${escapeHtml(r.ai_priority_band)}</span>
    </div>
    <ul class="hint" style="padding-left:18px;margin:0;">
      ${(ai.reasons || []).map((x) => `<li>${escapeHtml(x)}</li>`).join('')}
    </ul>`;

  const ovBand = document.getElementById('am-override-band');
  const ovReason = document.getElementById('am-override-reason');
  if (ovBand) ovBand.value = r.ai_override_band || '';
  if (ovReason) ovReason.value = r.ai_override_reason || '';

  document.getElementById('admin-modal').classList.remove('hidden');
}

function closeModal() {
  document.getElementById('admin-modal').classList.add('hidden');
}

document.getElementById('am-close').addEventListener('click', closeModal);
document.getElementById('am-cancel').addEventListener('click', closeModal);

document.getElementById('admin-update-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const id = document.getElementById('am-id').value;
  try {
    const res = await apiFetch(`/api/admin/reports/${id}/update`, {
      method: 'POST',
      body: {
        status: document.getElementById('am-status').value,
        assigned_department: document.getElementById('am-dept').value,
        remarks: document.getElementById('am-remarks').value.trim(),
        resolution_info: document.getElementById('am-resolution').value.trim(),
        internal_notes: document.getElementById('am-notes').value.trim(),
        is_hidden: document.getElementById('am-hidden').checked,
        ai_override_band: document.getElementById('am-override-band')?.value || '',
        ai_override_reason: document.getElementById('am-override-reason')?.value.trim() || '',
      },
    });
    showToast(res.message, 'success');
    closeModal();
    await Promise.all([loadAnalytics(), loadReports()]);
  } catch (err) {
    showToast(err.message, 'error');
  }
});

['adm-sort', 'adm-band', 'adm-cat'].forEach((id) => {
  document.getElementById(id).addEventListener('change', loadReports);
});
document.getElementById('adm-q').addEventListener('input', loadReports);
document.getElementById('admin-refresh-btn').addEventListener('click', () => {
  loadAnalytics();
  loadReports();
});

loadAnalytics();
loadReports();
