import { apiFetch, bandClass, escapeHtml, showToast } from './api.js';

const form = document.getElementById('report-form');
const imagesInput = document.getElementById('images');
const videoInput = document.getElementById('video');
const errEl = document.getElementById('submit-error');
let previewTimer = null;

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 320);
}

async function runPreview() {
  const title = document.getElementById('title').value.trim();
  const description = document.getElementById('description').value.trim();
  if (!title && !description) return;

  try {
    const res = await apiFetch('/api/ai/preview', {
      method: 'POST',
      body: {
        title,
        description,
        category: document.getElementById('category').value,
        location: document.getElementById('location').value.trim(),
        address: document.getElementById('address').value.trim(),
        additional_info: document.getElementById('additional_info').value.trim(),
        duration_days: Number(document.getElementById('duration_days').value) || 3,
        people_affected: document.getElementById('people_affected').value,
        safety_risk: document.getElementById('safety_risk').checked,
        image_count: imagesInput.files.length,
        has_video: videoInput.files.length > 0,
        has_coords: Boolean(document.getElementById('latitude').value),
      },
    });
    renderPreview(res);
  } catch {
    // quiet preview error
  }
}

function renderPreview(ai) {
  document.getElementById('ai-score-value').textContent = `${ai.priority_score}%`;
  const badge = document.getElementById('ai-band-badge');
  badge.className = bandClass(ai.priority_band);
  badge.textContent = ai.priority_band;

  const sigList = document.getElementById('ai-signals-list');
  sigList.innerHTML = Object.values(ai.signals || {}).map((s) => `
    <div class="signal-bar-row">
      <div class="flex items-center justify-between" style="font-size:12px;">
        <span>${escapeHtml(s.label)}</span>
        <strong>+${s.contribution} pts (${Math.round(s.weight * 100)}%)</strong>
      </div>
      <div class="signal-bar-track">
        <div class="signal-bar-fill" style="width:${Math.round(s.score * 100)}%;"></div>
      </div>
    </div>`).join('');

  document.getElementById('ai-reasons-list').innerHTML = (ai.reasons || [])
    .map((r) => `<li>${escapeHtml(r)}</li>`).join('');

  const dupBox = document.getElementById('ai-duplicates-box');
  const dupList = document.getElementById('ai-duplicates-list');
  if (ai.similar_reports && ai.similar_reports.length) {
    dupBox.classList.remove('hidden');
    dupList.innerHTML = ai.similar_reports.map((d) => `
      <div style="margin-bottom:4px;">
        <strong>${escapeHtml(d.complaint_code)}</strong>: ${escapeHtml(d.title)} (${Math.round(d.similarity * 100)}% match)
      </div>`).join('');
  } else {
    dupBox.classList.add('hidden');
  }
}

['title', 'description', 'category', 'location', 'address', 'additional_info', 'duration_days', 'people_affected', 'safety_risk']
  .forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', schedulePreview);
    if (el) el.addEventListener('change', schedulePreview);
  });

imagesInput.addEventListener('change', () => {
  const wrap = document.getElementById('image-previews');
  wrap.innerHTML = '';
  Array.from(imagesInput.files).slice(0, 5).forEach((f) => {
    const img = document.createElement('img');
    img.src = URL.createObjectURL(f);
    wrap.appendChild(img);
  });
  schedulePreview();
});

videoInput.addEventListener('change', () => {
  const wrap = document.getElementById('video-preview');
  wrap.innerHTML = '';
  if (videoInput.files[0]) {
    const v = document.createElement('video');
    v.src = URL.createObjectURL(videoInput.files[0]);
    v.muted = true;
    v.controls = true;
    wrap.appendChild(v);
  }
  schedulePreview();
});

document.getElementById('detect-loc-btn').addEventListener('click', () => {
  const status = document.getElementById('gps-status');
  if (!navigator.geolocation) {
    status.textContent = 'Geolocation is not supported in this browser. Please enter location manually.';
    return;
  }
  status.textContent = 'Detecting coordinates...';
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const lat = pos.coords.latitude.toFixed(5);
      const lng = pos.coords.longitude.toFixed(5);
      document.getElementById('latitude').value = lat;
      document.getElementById('longitude').value = lng;
      status.textContent = `GPS attached (${lat}, ${lng}). You can refine the area name above.`;
      showToast('GPS location captured!', 'success');
      schedulePreview();
    },
    () => {
      status.textContent = 'Location access denied. Manual entry works just fine.';
      showToast('Location permission denied — enter manually.', 'info');
    },
    { timeout: 8000 },
  );
});

const privacyWarnBox = document.getElementById('privacy-warning-box');
let privacyScreenTimer = null;

async function runPrivacyScreen() {
  if (!privacyWarnBox) return;
  const title = (document.getElementById('title')?.value || '').trim();
  const description = (document.getElementById('description')?.value || '').trim();
  const additional_info = (document.getElementById('additional_info')?.value || '').trim();
  if ((title + description + additional_info).length < 6) {
    privacyWarnBox.style.display = 'none';
    privacyWarnBox.innerHTML = '';
    return;
  }
  try {
    const res = await apiFetch('/api/privacy/screen', {
      method: 'POST',
      body: { title, description, additional_info },
    });
    const warnings = res.pii_warnings || [];
    if (warnings.length) {
      privacyWarnBox.style.display = 'block';
      privacyWarnBox.innerHTML = `<strong><i class="fa-solid fa-shield-halved"></i> Privacy warning:</strong><ul style="margin:6px 0 0;padding-left:18px;">${warnings.map((w) => `<li>${w.message.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</li>`).join('')}</ul>`;
    } else {
      privacyWarnBox.style.display = 'none';
      privacyWarnBox.innerHTML = '';
    }
  } catch {
    // Non-blocking warning check
  }
}

['title', 'description', 'additional_info'].forEach((id) => {
  const el = document.getElementById(id);
  if (el) {
    el.addEventListener('input', () => {
      clearTimeout(privacyScreenTimer);
      privacyScreenTimer = setTimeout(runPrivacyScreen, 450);
    });
  }
});

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  errEl.textContent = '';
  const btn = document.getElementById('submit-btn');
  btn.disabled = true;
  btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Analysing &amp; Submitting...';

  try {
    const fd = new FormData(form);
    const res = await apiFetch('/api/reports', { method: 'POST', body: fd });
    const r = res.report;
    document.getElementById('success-code').textContent = r.complaint_code;
    const aiBadge = document.getElementById('success-ai');
    aiBadge.className = bandClass(r.ai_priority_band);
    aiBadge.textContent = `AI ${r.ai_priority_score}% • ${r.ai_priority_band}`;
    document.getElementById('success-view-link').href = `/reports/${r.id}`;
    document.getElementById('success-modal').classList.remove('hidden');
    showToast(res.message, 'success');
  } catch (err) {
    errEl.textContent = err.message;
    showToast(err.message, 'error');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i class="fa-solid fa-paper-plane"></i> Submit Civic Report';
  }
});

runPreview();
