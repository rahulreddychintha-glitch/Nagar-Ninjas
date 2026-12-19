import { apiFetch, bandClass, escapeHtml, renderAvatar, shareReport, showToast, statusClass, timeAgo } from './api.js';

const root = document.getElementById('detail-root');
const reportId = document.querySelector('[data-report-id]').dataset.reportId;

async function loadDetail() {
  try {
    const { report: r, comments, history } = await apiFetch(`/api/reports/${reportId}`);
    const ai = r.ai_analysis || {};
    const img = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';

    const mediaHtml = r.video_path
      ? `<video src="${escapeHtml(r.video_path)}" poster="${escapeHtml(img)}" controls style="width:100%;max-height:460px;object-fit:contain;background:#090d16;border-radius:14px;"></video>`
      : `<img src="${escapeHtml(img)}" alt="${escapeHtml(r.title)}" style="width:100%;max-height:460px;object-fit:cover;border-radius:14px;" />`;

    const extraImgs = (r.image_paths || []).slice(1).map((p) =>
      `<img src="${escapeHtml(p)}" style="width:92px;height:72px;object-fit:cover;border-radius:8px;border:1px solid var(--border);" />`
    ).join('');

    root.innerHTML = `
      <div class="detail-grid">
        <div>
          <div class="card" style="padding:18px;margin-bottom:18px;">
            <div class="flex items-center justify-between mb-3" style="flex-wrap:wrap;gap:8px;">
              <a href="/profile/${encodeURIComponent(r.author.username)}" class="flex items-center gap-2">
                ${renderAvatar(r.author, 'avatar-sm')}
                <div>
                  <strong>@${escapeHtml(r.author.username)}</strong>
                  <div class="hint">${escapeHtml(r.location)} &bull; ${timeAgo(r.created_at)}</div>
                </div>
              </a>
              <div class="flex items-center gap-2">
                ${r.is_demo ? '<span class="badge badge-demo">DEMO</span>' : ''}
                <span class="${statusClass(r.status)}">${escapeHtml(r.status)}</span>
              </div>
            </div>

            ${mediaHtml}
            ${extraImgs ? `<div class="preview-strip">${extraImgs}</div>` : ''}

            <div class="flex items-center gap-2 mt-3" style="flex-wrap:wrap;">
              <span class="badge badge-cat">${escapeHtml(r.category)}</span>
              <span class="${bandClass(r.ai_priority_band)}">AI Priority: ${r.ai_priority_score}% (${escapeHtml(r.ai_priority_band)})</span>
              <span class="hint">Complaint ID: <strong>${escapeHtml(r.complaint_code)}</strong></span>
            </div>

            <h1 style="font-size:22px;margin:12px 0 8px;">${escapeHtml(r.title)}</h1>
            <p style="color:var(--text-secondary);margin:0 0 12px;">${escapeHtml(r.description)}</p>

            ${r.address ? `<div class="hint mb-2"><i class="fa-solid fa-map-pin"></i> <strong>Address:</strong> ${escapeHtml(r.address)}</div>` : ''}
            ${r.assigned_department ? `<div class="hint mb-2"><i class="fa-solid fa-building"></i> <strong>Department:</strong> ${escapeHtml(r.assigned_department)}</div>` : ''}
            ${r.resolution_info ? `<div style="background:#f0fdf4;border:1px solid #bbf7d0;color:#14532d;padding:10px 12px;border-radius:10px;margin:10px 0;"><strong>Resolution Update:</strong> ${escapeHtml(r.resolution_info)}</div>` : ''}

            <div class="flex items-center gap-2 mt-3" style="flex-wrap:wrap;">
              <button id="det-like-btn" class="btn ${r.liked ? 'btn-danger' : 'btn-secondary'} btn-sm" type="button">
                <i class="${r.liked ? 'fa-solid' : 'fa-regular'} fa-heart"></i> <span id="det-like-count">${r.likes_count}</span> Supports
              </button>
              <button id="det-save-btn" class="btn btn-secondary btn-sm" type="button">
                <i class="${r.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark"></i> ${r.saved ? 'Saved' : 'Save'}
              </button>
              <button id="det-share-btn" class="btn btn-secondary btn-sm" type="button">
                <i class="fa-regular fa-paper-plane"></i> Share
              </button>
            </div>
          </div>

          <div class="card" id="comments" style="padding:18px;">
            <h3 class="mb-3">Citizen Comments (${comments.length})</h3>
            <div id="det-comments-list" class="mb-3">
              ${comments.length ? comments.map((c) => `
                <div class="flex gap-2" style="padding:10px 0;border-bottom:1px solid #f2f4f7;">
                  ${renderAvatar(c, 'avatar-sm')}
                  <div>
                    <strong style="font-size:13px;">@${escapeHtml(c.username)}</strong>
                    <span class="hint" style="margin-left:6px;">${timeAgo(c.created_at)}</span>
                    <div style="font-size:13.5px;color:var(--text-secondary);margin-top:2px;">${escapeHtml(c.comment_text)}</div>
                  </div>
                </div>`).join('') : '<p class="hint">No comments yet. Share a local update or confirm this issue!</p>'}
            </div>
            <form id="det-comment-form" class="flex gap-2">
              <input id="det-comment-input" class="input" placeholder="Write a comment..." maxlength="500" required />
              <button type="submit" class="btn btn-primary">Post</button>
            </form>
          </div>
        </div>

        <div>
          <!-- AI Explainability Panel -->
          <div class="card" style="padding:18px;margin-bottom:18px;">
            <div class="flex items-center justify-between mb-3">
              <h3 style="font-size:15px;"><i class="fa-solid fa-brain" style="color:var(--indigo);"></i> AI Priority Analysis</h3>
              <span class="${bandClass(r.ai_priority_band)}">${r.ai_priority_score}%</span>
            </div>
            ${Object.values(ai.signals || {}).map((s) => `
              <div class="signal-bar-row">
                <div class="flex items-center justify-between" style="font-size:12px;">
                  <span>${escapeHtml(s.label)}</span>
                  <strong>+${s.contribution}</strong>
                </div>
                <div class="signal-bar-track">
                  <div class="signal-bar-fill" style="width:${Math.round(s.score * 100)}%;"></div>
                </div>
              </div>`).join('')}
            <div class="mt-3">
              <strong style="font-size:12.5px;">Reasons</strong>
              <ul class="hint" style="padding-left:18px;margin:6px 0 0;">
                ${(ai.reasons || []).map((x) => `<li>${escapeHtml(x)}</li>`).join('')}
              </ul>
            </div>
            <p class="hint mt-3" style="font-size:11px;margin-bottom:0;">
              ${escapeHtml(ai.disclaimer || 'Estimated urgency for human triage only.')}
            </p>
          </div>

          <!-- Transparent Complaint Timeline -->
          <div class="card" style="padding:18px;">
            <h3 style="font-size:15px;margin-bottom:14px;"><i class="fa-solid fa-timeline" style="color:var(--brand);"></i> Complaint History</h3>
            <div class="timeline">
              ${history.map((h) => `
                <div class="timeline-item">
                  <div class="timeline-dot"></div>
                  <div style="font-size:13px;font-weight:700;">${escapeHtml(h.new_status)}</div>
                  <div class="hint" style="font-size:12px;">${escapeHtml(h.remarks)}</div>
                  <div class="hint" style="font-size:11px;margin-top:2px;">
                    ${escapeHtml(h.updated_by_name)} &bull; ${timeAgo(h.created_at)}
                  </div>
                </div>`).join('')}
            </div>
          </div>
        </div>
      </div>`;

    document.getElementById('det-like-btn').addEventListener('click', async () => {
      const res = await apiFetch(`/api/reports/${reportId}/like`, { method: 'POST' });
      loadDetail();
      showToast(res.liked ? 'Support added!' : 'Support removed.', 'info');
    });

    document.getElementById('det-save-btn').addEventListener('click', async () => {
      const res = await apiFetch(`/api/reports/${reportId}/save`, { method: 'POST' });
      loadDetail();
      showToast(res.saved ? 'Saved!' : 'Removed from saved.', 'info');
    });

    document.getElementById('det-share-btn').addEventListener('click', () => shareReport(r.id, r.title));

    document.getElementById('det-comment-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = document.getElementById('det-comment-input').value.trim();
      if (!text) return;
      await apiFetch(`/api/reports/${reportId}/comments`, { method: 'POST', body: { comment_text: text } });
      showToast('Comment posted!', 'success');
      loadDetail();
    });
  } catch (err) {
    root.innerHTML = `<div class="card empty-state"><p>${escapeHtml(err.message)}</p></div>`;
  }
}

loadDetail();
