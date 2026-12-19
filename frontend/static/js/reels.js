import {
  apiFetch, escapeHtml, LocalPrefs, renderAvatar, shareReport, showToast,
} from './api.js';

const container = document.getElementById('reels-container');
let currentCategory = 'All';
let isMuted = LocalPrefs.get('mute_reels', true);
let observer = null;

function buildReelSlide(r) {
  const poster = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
  return `
  <section class="reel-slide" data-reel-id="${r.id}">
    <div class="reel-frame">
      <video src="${escapeHtml(r.video_path)}" poster="${escapeHtml(poster)}" loop playsinline ${isMuted ? 'muted' : ''} preload="auto"></video>
      <div class="reel-gradient"></div>

      <button type="button" class="reel-act-btn" data-mute-btn style="position:absolute;top:64px;right:14px;font-size:16px;background:rgba(0,0,0,0.5);width:36px;height:36px;border-radius:50%;display:grid;place-items:center;">
        <i class="fa-solid ${isMuted ? 'fa-volume-xmark' : 'fa-volume-high'}"></i>
      </button>

      <div class="reel-overlay-info">
        <div class="flex items-center gap-2 mb-3" style="flex-wrap:wrap;">
          <span class="ai-pill-float">
            <span class="ai-dot ${escapeHtml(r.ai_priority_band)}"></span>
            AI ${r.ai_priority_score}% &bull; ${escapeHtml(r.ai_priority_band)}
          </span>
          <span class="badge" style="background:rgba(255,255,255,0.2);color:#fff;border-color:rgba(255,255,255,0.25);">${escapeHtml(r.status)}</span>
        </div>

        <div class="flex items-center gap-2" style="margin-bottom:8px;">
          <a href="/profile/${encodeURIComponent(r.author.username)}" class="flex items-center gap-2">
            ${renderAvatar(r.author, 'avatar-sm')}
            <strong>@${escapeHtml(r.author.username)}</strong>
          </a>
          <button type="button" class="btn btn-sm" data-follow-reel="${r.author.id}" style="padding:3px 10px;background:rgba(255,255,255,0.18);color:#fff;border:1px solid rgba(255,255,255,0.4);font-size:11.5px;">
            ${r.following_author ? 'Following' : 'Follow'}
          </button>
        </div>

        <div style="font-weight:700;font-size:15px;margin-bottom:4px;">${escapeHtml(r.title)}</div>
        <p style="margin:0 0 6px;font-size:12.5px;color:rgba(255,255,255,0.88);">${escapeHtml(r.description.slice(0, 120))}${r.description.length > 120 ? '...' : ''}</p>
        <div style="font-size:11.5px;color:rgba(255,255,255,0.78);">
          <i class="fa-solid fa-location-dot"></i> ${escapeHtml(r.location)} &bull; ${escapeHtml(r.category)}
        </div>
      </div>

      <div class="reel-actions">
        <button type="button" class="reel-act-btn ${r.liked ? 'liked' : ''}" data-reel-like="${r.id}">
          <i class="${r.liked ? 'fa-solid' : 'fa-regular'} fa-heart"></i>
          <span data-reel-likes="${r.id}">${r.likes_count}</span>
        </button>
        <a href="/reports/${r.id}#comments" class="reel-act-btn">
          <i class="fa-regular fa-comment"></i>
          <span>${r.comments_count}</span>
        </a>
        <button type="button" class="reel-act-btn" data-reel-share="${r.id}" data-share-title="${escapeHtml(r.title)}">
          <i class="fa-regular fa-paper-plane"></i>
          <span>Share</span>
        </button>
        <button type="button" class="reel-act-btn ${r.saved ? 'saved' : ''}" data-reel-save="${r.id}">
          <i class="${r.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark"></i>
          <span>Save</span>
        </button>
        <a href="/reports/${r.id}" class="reel-act-btn" title="View details">
          <i class="fa-solid fa-circle-info"></i>
          <span>Track</span>
        </a>
      </div>
    </div>
  </section>`;
}

async function loadReels() {
  container.innerHTML = '<div class="reel-slide"><p style="color:#94a3b8;"><i class="fa-solid fa-spinner fa-spin"></i> Loading Reels...</p></div>';
  try {
    const data = await apiFetch(`/api/reports?has_video=1&category=${encodeURIComponent(currentCategory)}&sort=critical`);
    if (!data.reports.length) {
      container.innerHTML = `
        <div class="reel-slide">
          <div style="text-align:center;color:#cbd5e1;padding:24px;">
            <i class="fa-solid fa-film" style="font-size:40px;margin-bottom:12px;"></i>
            <h3>No video reels in ${escapeHtml(currentCategory)} yet</h3>
            <p class="hint" style="color:#94a3b8;">Upload a short video when submitting a report to appear here.</p>
            <a href="/create" class="btn btn-primary mt-3">Create Video Report</a>
          </div>
        </div>`;
      return;
    }

    container.innerHTML = data.reports.map(buildReelSlide).join('');
    bindReelEvents();
    setupAutoplay();
  } catch (err) {
    container.innerHTML = `<div class="reel-slide"><p style="color:#f87171;">${escapeHtml(err.message)}</p></div>`;
  }
}

function setupAutoplay() {
  if (observer) observer.disconnect();
  observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        const video = entry.target.querySelector('video');
        if (!video) return;
        if (entry.isIntersecting && entry.intersectionRatio >= 0.65) {
          video.muted = isMuted;
          video.play().catch(() => {});
        } else {
          video.pause();
        }
      });
    },
    { threshold: [0.3, 0.65, 0.9] },
  );
  container.querySelectorAll('.reel-slide').forEach((s) => observer.observe(s));
}

function bindReelEvents() {
  container.querySelectorAll('[data-mute-btn]').forEach((btn) => {
    btn.addEventListener('click', () => {
      isMuted = !isMuted;
      LocalPrefs.set('mute_reels', isMuted);
      container.querySelectorAll('video').forEach((v) => { v.muted = isMuted; });
      container.querySelectorAll('[data-mute-btn]').forEach((b) => {
        b.innerHTML = `<i class="fa-solid ${isMuted ? 'fa-volume-xmark' : 'fa-volume-high'}"></i>`;
      });
    });
  });

  container.querySelectorAll('video').forEach((vid) => {
    vid.addEventListener('click', () => {
      if (vid.paused) vid.play().catch(() => {});
      else vid.pause();
    });
  });

  container.querySelectorAll('[data-reel-like]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.reelLike;
      const res = await apiFetch(`/api/reports/${id}/like`, { method: 'POST' });
      btn.classList.toggle('liked', res.liked);
      btn.querySelector('i').className = `${res.liked ? 'fa-solid' : 'fa-regular'} fa-heart`;
      btn.querySelector(`[data-reel-likes="${id}"]`).textContent = res.likes_count;
    });
  });

  container.querySelectorAll('[data-reel-save]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const res = await apiFetch(`/api/reports/${btn.dataset.reelSave}/save`, { method: 'POST' });
      btn.classList.toggle('saved', res.saved);
      btn.querySelector('i').className = `${res.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark`;
      showToast(res.saved ? 'Reel saved!' : 'Removed from saved.', 'info');
    });
  });

  container.querySelectorAll('[data-reel-share]').forEach((btn) => {
    btn.addEventListener('click', () => shareReport(btn.dataset.reelShare, btn.dataset.shareTitle));
  });

  container.querySelectorAll('[data-follow-reel]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const res = await apiFetch(`/api/users/${btn.dataset.followReel}/follow`, { method: 'POST' });
        btn.textContent = res.following ? 'Following' : 'Follow';
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  });
}

document.querySelectorAll('#reels-category-bar .reel-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#reels-category-bar .reel-chip').forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');
    currentCategory = chip.dataset.category;
    loadReels();
  });
});

loadReels();
