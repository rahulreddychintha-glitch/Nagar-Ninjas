import {
  apiFetch, escapeHtml, LocalPrefs, renderAvatar, shareReport, showToast, timeAgo,
} from './api.js';

const STATE_KEY = 'nn_reels_state_v1';
const PAGE_SIZE = 10;

const container = document.getElementById('reels-container');
const refreshBtn = document.getElementById('reels-refresh-btn');

// Comments sheet elements
const commentsBackdrop = document.getElementById('reel-comments-backdrop');
const commentsSheet = document.getElementById('reel-comments-sheet');
const commentsCloseBtn = document.getElementById('reel-comments-close');
const commentsTitle = document.getElementById('reel-comments-title');
const commentsSubtitle = document.getElementById('reel-comments-subtitle');
const commentsList = document.getElementById('reel-comments-list');
const commentForm = document.getElementById('reel-comment-form');
const commentInput = document.getElementById('reel-comment-input');
const commentSubmitBtn = document.getElementById('reel-comment-submit');

// Flag sheet elements
const flagBackdrop = document.getElementById('reel-flag-backdrop');
const flagSheet = document.getElementById('reel-flag-sheet');
const flagCloseBtn = document.getElementById('reel-flag-close');
const flagForm = document.getElementById('reel-flag-form');
const flagTypeEl = document.getElementById('reel-flag-type');
const flagReasonEl = document.getElementById('reel-flag-reason');
const flagErrEl = document.getElementById('reel-flag-error');
const flagSubmitBtn = document.getElementById('reel-flag-submit');

let currentCategory = 'All';
let isMuted = LocalPrefs.get('mute_reels', true);
let observer = null;
let loadedReports = [];
let loadedIds = new Set();
let currentOffset = 0;
let hasMore = false;
let isLoading = false;
let activeReelId = null;
let openCommentReelId = null;
let openFlagReelId = null;
let sortMode = 'critical';
let scrollSaveTimer = null;

function readSavedState() {
  try {
    const raw = window.sessionStorage.getItem(STATE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveState() {
  try {
    window.sessionStorage.setItem(STATE_KEY, JSON.stringify({
      category: currentCategory,
      sortMode,
      activeReelId,
      scrollTop: container ? container.scrollTop : 0,
    }));
  } catch {
    // ignore storage errors
  }
}

function buildReelSlide(r) {
  const poster = (r.image_paths && r.image_paths[0]) || '/static/images/issue_other_1.svg';
  const handle = r.anonymous_username || r.author?.public_handle || r.author?.username || 'anonymous_citizen';
  const locality = r.locality || r.city || r.location || 'Local area';
  const canFollow = r.author && r.author.id !== null && r.author.id !== undefined && !r.is_owner;
  const effBand = r.effective_priority_band || r.ai_priority_band || 'Low';

  return `
  <section class="reel-slide" data-reel-id="${r.id}">
    <div class="reel-frame">
      <video src="${escapeHtml(r.video_path)}" poster="${escapeHtml(poster)}" loop playsinline ${isMuted ? 'muted' : ''} preload="metadata"></video>
      <div class="reel-gradient"></div>

      <button type="button" class="reel-act-btn reel-mute-btn" data-mute-btn aria-label="${isMuted ? 'Unmute video' : 'Mute video'}">
        <i class="fa-solid ${isMuted ? 'fa-volume-xmark' : 'fa-volume-high'}" aria-hidden="true"></i>
      </button>

      <div class="reel-overlay-info">
        <div class="flex items-center gap-2 mb-3" style="flex-wrap:wrap;">
          <span class="ai-pill-float" title="Automated rule-based triage urgency score (0–100)">
            <span class="ai-dot ${escapeHtml(effBand)}"></span>
            Urgency ${Math.round(Number(r.ai_priority_score || 0))}/100 &bull; ${escapeHtml(effBand)}
          </span>
          <span class="badge" style="background:rgba(255,255,255,0.18);color:#fff;border-color:rgba(255,255,255,0.28);">${escapeHtml(r.status)}</span>
        </div>

        <div class="flex items-center gap-2" style="margin-bottom:8px;">
          <a href="/profile/${encodeURIComponent(handle)}" class="flex items-center gap-2">
            ${renderAvatar({ ...r.author, username: handle, full_name: r.author?.display_name || 'NN' }, 'avatar-sm')}
            <strong>@${escapeHtml(handle)}</strong>
          </a>
          ${canFollow ? `
            <button type="button" class="btn btn-sm" data-follow-reel="${r.author.id}" style="padding:3px 10px;min-height:28px;background:rgba(255,255,255,0.18);color:#fff;border:1px solid rgba(255,255,255,0.4);font-size:11.5px;border-radius:999px;">
              ${r.following_author ? 'Following' : 'Follow'}
            </button>` : ''}
        </div>

        <div style="font-weight:700;font-size:15px;margin-bottom:4px;">${escapeHtml(r.title)}</div>
        <p style="margin:0 0 6px;font-size:12.5px;color:rgba(255,255,255,0.88);">${escapeHtml(r.description.slice(0, 115))}${r.description.length > 115 ? '...' : ''}</p>
        <div style="font-size:11.5px;color:rgba(255,255,255,0.8);">
          <i class="fa-solid fa-location-dot" aria-hidden="true"></i> ${escapeHtml(locality)} &bull; ${escapeHtml(r.category)}
        </div>
      </div>

      <div class="reel-actions">
        <button type="button" class="reel-act-btn ${r.liked ? 'liked' : ''}" data-reel-like="${r.id}" aria-label="Support reel" aria-pressed="${r.liked ? 'true' : 'false'}">
          <i class="${r.liked ? 'fa-solid' : 'fa-regular'} fa-heart" aria-hidden="true"></i>
          <span data-reel-likes="${r.id}">${r.likes_count}</span>
        </button>
        <button type="button" class="reel-act-btn" data-reel-comments="${r.id}" data-reel-title="${escapeHtml(r.title)}" aria-label="Open comments">
          <i class="fa-regular fa-comment" aria-hidden="true"></i>
          <span data-reel-comments-count="${r.id}">${r.comments_count}</span>
        </button>
        <button type="button" class="reel-act-btn" data-reel-share="${r.id}" data-share-title="${escapeHtml(r.title)}" aria-label="Share reel">
          <i class="fa-regular fa-paper-plane" aria-hidden="true"></i>
          <span>Share</span>
        </button>
        <button type="button" class="reel-act-btn ${r.saved ? 'saved' : ''}" data-reel-save="${r.id}" aria-label="Save reel" aria-pressed="${r.saved ? 'true' : 'false'}">
          <i class="${r.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark" aria-hidden="true"></i>
          <span>${r.saved ? 'Saved' : 'Save'}</span>
        </button>
        <button type="button" class="reel-act-btn" data-reel-flag="${r.id}" aria-label="Report reel" title="Report reel">
          <i class="fa-regular fa-flag" aria-hidden="true"></i>
          <span>Report</span>
        </button>
        <a href="/reports/${r.id}" class="reel-act-btn" title="View full record and timeline" aria-label="Track details">
          <i class="fa-solid fa-circle-info" aria-hidden="true"></i>
          <span>Details</span>
        </a>
      </div>
    </div>
  </section>`;
}

function bindSlideEvents(scope) {
  scope.querySelectorAll('[data-mute-btn]').forEach((btn) => {
    btn.addEventListener('click', () => {
      isMuted = !isMuted;
      LocalPrefs.set('mute_reels', isMuted);
      container.querySelectorAll('video').forEach((v) => { v.muted = isMuted; });
      container.querySelectorAll('[data-mute-btn]').forEach((b) => {
        b.setAttribute('aria-label', isMuted ? 'Unmute video' : 'Mute video');
        b.innerHTML = `<i class="fa-solid ${isMuted ? 'fa-volume-xmark' : 'fa-volume-high'}" aria-hidden="true"></i>`;
      });
    });
  });

  scope.querySelectorAll('video').forEach((vid) => {
    vid.addEventListener('click', () => {
      if (vid.paused) vid.play().catch(() => {});
      else vid.pause();
    });
  });

  scope.querySelectorAll('[data-reel-like]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      const id = btn.dataset.reelLike;
      btn.disabled = true;
      try {
        const res = await apiFetch(`/api/reports/${id}/like`, { method: 'POST' });
        btn.classList.toggle('liked', res.liked);
        btn.setAttribute('aria-pressed', String(res.liked));
        btn.querySelector('i').className = `${res.liked ? 'fa-solid' : 'fa-regular'} fa-heart`;
        const countEl = btn.querySelector(`[data-reel-likes="${id}"]`);
        if (countEl) countEl.textContent = res.likes_count;
      } catch (err) {
        showToast(err.message || 'Could not update like right now.', 'error');
      } finally {
        btn.disabled = false;
      }
    });
  });

  scope.querySelectorAll('[data-reel-save]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        const res = await apiFetch(`/api/reports/${btn.dataset.reelSave}/save`, { method: 'POST' });
        btn.classList.toggle('saved', res.saved);
        btn.setAttribute('aria-pressed', String(res.saved));
        btn.querySelector('i').className = `${res.saved ? 'fa-solid' : 'fa-regular'} fa-bookmark`;
        const labelEl = btn.querySelector('span');
        if (labelEl) labelEl.textContent = res.saved ? 'Saved' : 'Save';
        showToast(res.saved ? 'Reel saved!' : 'Removed from saved.', 'info');
      } catch (err) {
        showToast(err.message || 'Could not save reel right now.', 'error');
      } finally {
        btn.disabled = false;
      }
    });
  });

  scope.querySelectorAll('[data-reel-comments]').forEach((btn) => {
    btn.addEventListener('click', () => {
      openCommentsSheet(btn.dataset.reelComments, btn.dataset.reelTitle || '');
    });
  });

  scope.querySelectorAll('[data-reel-flag]').forEach((btn) => {
    btn.addEventListener('click', () => {
      openFlagSheet(btn.dataset.reelFlag);
    });
  });

  scope.querySelectorAll('[data-reel-share]').forEach((btn) => {
    btn.addEventListener('click', () => shareReport(btn.dataset.reelShare, btn.dataset.shareTitle));
  });

  scope.querySelectorAll('[data-follow-reel]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        const res = await apiFetch(`/api/users/${btn.dataset.followReel}/follow`, { method: 'POST' });
        btn.textContent = res.following ? 'Following' : 'Follow';
      } catch (err) {
        showToast(err.message || 'Could not update follow status.', 'error');
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function setupAutoplay() {
  if (observer) observer.disconnect();
  observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        const video = entry.target.querySelector('video');
        if (!video) return;
        const slideId = entry.target.dataset.reelId;
        if (entry.isIntersecting && entry.intersectionRatio >= 0.65) {
          activeReelId = slideId;
          saveState();
          // Don't force-play video behind an open comments/flag dialog
          if (!openCommentReelId && !openFlagReelId && document.visibilityState === 'visible') {
            video.muted = isMuted;
            video.play().catch(() => {});
          }
          // Preload next batch when viewing one of the last 2 reels
          const idx = loadedReports.findIndex((r) => String(r.id) === String(slideId));
          if (hasMore && !isLoading && idx >= loadedReports.length - 2) {
            loadReels({ append: true });
          }
        } else {
          video.pause();
        }
      });
    },
    { root: container, threshold: [0.3, 0.65, 0.9] },
  );
  container.querySelectorAll('.reel-slide[data-reel-id]').forEach((s) => observer.observe(s));
}

function restorePosition(saved) {
  if (!saved || saved.category !== currentCategory) return;
  if (saved.activeReelId) {
    const target = container.querySelector(`.reel-slide[data-reel-id="${saved.activeReelId}"]`);
    if (target) {
      target.scrollIntoView({ behavior: 'instant', block: 'start' });
      activeReelId = String(saved.activeReelId);
      return;
    }
  }
  if (saved.scrollTop > 0) {
    container.scrollTop = saved.scrollTop;
  }
}

async function loadReels({ append = false, refresh = false, restoreFrom = null } = {}) {
  if (isLoading) return;
  isLoading = true;

  if (refresh && refreshBtn) {
    refreshBtn.classList.add('is-spinning');
    // Alternate sort on manual refresh so fresh/different reels surface when available
    sortMode = sortMode === 'critical' ? 'latest' : 'critical';
  }

  if (!append) {
    currentOffset = 0;
    loadedReports = [];
    loadedIds = new Set();
    hasMore = false;
    container.innerHTML = '<div class="reel-slide"><p style="color:#94a3b8;"><i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i> Loading Reels...</p></div>';
  }

  try {
    const url = `/api/reports?has_video=1&category=${encodeURIComponent(currentCategory)}&sort=${encodeURIComponent(sortMode)}&limit=${PAGE_SIZE}&offset=${currentOffset}`;
    const data = await apiFetch(url);
    const incoming = (data.reports || []).filter((r) => !loadedIds.has(r.id));
    incoming.forEach((r) => {
      loadedIds.add(r.id);
      loadedReports.push(r);
    });
    currentOffset += (data.reports || []).length;
    hasMore = Boolean(data.has_more);

    if (!loadedReports.length) {
      container.innerHTML = `
        <div class="reel-slide">
          <div style="text-align:center;color:#cbd5e1;padding:24px;">
            <i class="fa-solid fa-film" style="font-size:40px;margin-bottom:12px;" aria-hidden="true"></i>
            <h3 style="color:#fff;">No video reels in ${escapeHtml(currentCategory)} yet</h3>
            <p class="hint" style="color:#94a3b8;">Upload a short video when submitting a report to appear here.</p>
            <a href="/create" class="btn btn-primary mt-3">Create Video Report</a>
          </div>
        </div>`;
      return;
    }

    if (!append) {
      container.innerHTML = loadedReports.map(buildReelSlide).join('');
      bindSlideEvents(container);
      if (restoreFrom) {
        restorePosition(restoreFrom);
      } else {
        container.scrollTop = 0;
      }
    } else if (incoming.length) {
      const frag = document.createElement('div');
      frag.innerHTML = incoming.map(buildReelSlide).join('');
      const newSlides = Array.from(frag.children);
      newSlides.forEach((el) => container.appendChild(el));
      bindSlideEvents(container);
    }

    setupAutoplay();
    saveState();
  } catch (err) {
    if (!append) {
      container.innerHTML = `
        <div class="reel-slide">
          <div style="text-align:center;padding:24px;">
            <p style="color:#fca5a5;margin-bottom:12px;">${escapeHtml(err.message || 'Unable to load reels.')}</p>
            <button type="button" class="btn btn-secondary btn-sm" id="reels-retry-btn">Try again</button>
          </div>
        </div>`;
      const retryBtn = document.getElementById('reels-retry-btn');
      if (retryBtn) retryBtn.addEventListener('click', () => loadReels());
    } else {
      showToast(err.message || 'Could not load more reels.', 'error');
    }
  } finally {
    isLoading = false;
    if (refreshBtn) refreshBtn.classList.remove('is-spinning');
  }
}

/* ---------- In-Place Comments Sheet ---------- */
function renderComments(comments) {
  if (!comments || !comments.length) {
    commentsList.innerHTML = '<p class="hint" style="text-align:center;padding:28px 12px;">No comments yet. Share a local update or confirm this issue!</p>';
    return;
  }
  commentsList.innerHTML = comments.map((c) => `
    <div class="reel-comment-row">
      ${renderAvatar({ username: c.username || 'anonymous_citizen', full_name: c.full_name || 'NN' }, 'avatar-sm')}
      <div style="min-width:0;flex:1;">
        <div style="display:flex;align-items:baseline;gap:6px;flex-wrap:wrap;">
          <strong style="font-size:13px;color:var(--navy);">@${escapeHtml(c.username || 'anonymous_citizen')}</strong>
          <span class="hint" style="font-size:11.5px;">${timeAgo(c.created_at)}</span>
        </div>
        <div style="font-size:13.5px;color:var(--text-secondary);margin-top:2px;word-break:break-word;">${escapeHtml(c.comment_text)}</div>
      </div>
    </div>`).join('');
}

function getActiveVideo(reelId) {
  if (!reelId) return null;
  const slide = container.querySelector(`.reel-slide[data-reel-id="${reelId}"]`);
  return slide ? slide.querySelector('video') : null;
}

async function openCommentsSheet(reelId, title = '') {
  openCommentReelId = String(reelId);
  commentsTitle.textContent = 'Comments';
  commentsSubtitle.textContent = title ? title.slice(0, 60) : '';
  commentsList.innerHTML = '<p class="hint" style="text-align:center;padding:24px 0;"><i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i> Loading comments...</p>';
  commentsBackdrop.classList.remove('hidden');
  commentsSheet.classList.remove('hidden');
  const vid = getActiveVideo(openCommentReelId);
  if (vid) vid.pause();

  try {
    window.history.pushState({ reelOverlay: 'comments', reelId: openCommentReelId }, '', '#comments');
  } catch {
    // ignore history error
  }

  try {
    const data = await apiFetch(`/api/reports/${openCommentReelId}/comments`);
    renderComments(data.comments || []);
    const countEl = container.querySelector(`[data-reel-comments-count="${openCommentReelId}"]`);
    if (countEl && Array.isArray(data.comments)) countEl.textContent = data.comments.length;
    setTimeout(() => commentInput.focus(), 120);
  } catch (err) {
    commentsList.innerHTML = `<p class="hint" style="color:#b91c1c;text-align:center;padding:24px 12px;">${escapeHtml(err.message || 'Could not load comments.')}</p>`;
  }
}

function closeCommentsSheet({ fromPopState = false } = {}) {
  if (!openCommentReelId) return;
  const prevReelId = openCommentReelId;
  openCommentReelId = null;
  commentsBackdrop.classList.add('hidden');
  commentsSheet.classList.add('hidden');

  if (!fromPopState && window.location.hash === '#comments') {
    window.history.back();
    return;
  }

  const vid = getActiveVideo(prevReelId);
  if (vid && document.visibilityState === 'visible') {
    vid.muted = isMuted;
    vid.play().catch(() => {});
  }
}

commentsCloseBtn.addEventListener('click', () => closeCommentsSheet());
commentsBackdrop.addEventListener('click', () => closeCommentsSheet());

commentForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!openCommentReelId || commentSubmitBtn.disabled) return;
  const text = commentInput.value.trim();
  if (!text) return;
  commentSubmitBtn.disabled = true;
  try {
    const res = await apiFetch(`/api/reports/${openCommentReelId}/comments`, {
      method: 'POST',
      body: { comment_text: text },
    });
    commentInput.value = '';
    // Re-fetch comments so list and count stay exact without leaving Reels
    const data = await apiFetch(`/api/reports/${openCommentReelId}/comments`);
    renderComments(data.comments || []);
    commentsList.scrollTop = commentsList.scrollHeight;
    const countEl = container.querySelector(`[data-reel-comments-count="${openCommentReelId}"]`);
    if (countEl && res.comments_count !== undefined) {
      countEl.textContent = res.comments_count;
    } else if (countEl && Array.isArray(data.comments)) {
      countEl.textContent = data.comments.length;
    }
    showToast('Comment posted!', 'success');
  } catch (err) {
    showToast(err.message || 'Could not post comment.', 'error');
  } finally {
    commentSubmitBtn.disabled = false;
  }
});

/* ---------- In-Place Flag / Report Sheet ---------- */
function openFlagSheet(reelId) {
  openFlagReelId = String(reelId);
  flagErrEl.textContent = '';
  flagReasonEl.value = '';
  flagBackdrop.classList.remove('hidden');
  flagSheet.classList.remove('hidden');
  const vid = getActiveVideo(openFlagReelId);
  if (vid) vid.pause();
  try {
    window.history.pushState({ reelOverlay: 'flag', reelId: openFlagReelId }, '', '#report');
  } catch {
    // ignore
  }
}

function closeFlagSheet({ fromPopState = false } = {}) {
  if (!openFlagReelId) return;
  const prevId = openFlagReelId;
  openFlagReelId = null;
  flagBackdrop.classList.add('hidden');
  flagSheet.classList.add('hidden');
  if (!fromPopState && window.location.hash === '#report') {
    window.history.back();
    return;
  }
  const vid = getActiveVideo(prevId);
  if (vid && document.visibilityState === 'visible') {
    vid.muted = isMuted;
    vid.play().catch(() => {});
  }
}

flagCloseBtn.addEventListener('click', () => closeFlagSheet());
flagBackdrop.addEventListener('click', () => closeFlagSheet());

flagForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!openFlagReelId || flagSubmitBtn.disabled) return;
  flagErrEl.textContent = '';
  const reason = flagReasonEl.value.trim();
  if (reason.length < 5) {
    flagErrEl.textContent = 'Please provide at least 5 characters describing the issue.';
    return;
  }
  flagSubmitBtn.disabled = true;
  try {
    const res = await apiFetch(`/api/reports/${openFlagReelId}/flag`, {
      method: 'POST',
      body: { flag_type: flagTypeEl.value, reason },
    });
    showToast(res.message || 'Reported for review.', 'success');
    closeFlagSheet();
  } catch (err) {
    flagErrEl.textContent = err.message || 'Could not submit report.';
  } finally {
    flagSubmitBtn.disabled = false;
  }
});

/* ---------- Browser Back / Keyboard / Visibility Handling ---------- */
window.addEventListener('popstate', () => {
  if (openCommentReelId) closeCommentsSheet({ fromPopState: true });
  if (openFlagReelId) closeFlagSheet({ fromPopState: true });
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (openCommentReelId) closeCommentsSheet();
    else if (openFlagReelId) closeFlagSheet();
  }
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') {
    container.querySelectorAll('video').forEach((v) => v.pause());
    saveState();
  }
});

window.addEventListener('pagehide', saveState);

container.addEventListener('scroll', () => {
  clearTimeout(scrollSaveTimer);
  scrollSaveTimer = setTimeout(saveState, 150);
}, { passive: true });

/* ---------- Filter Bar & Refresh ---------- */
document.querySelectorAll('#reels-category-bar .reel-chip[data-category]').forEach((chip) => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#reels-category-bar .reel-chip[data-category]').forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');
    currentCategory = chip.dataset.category;
    activeReelId = null;
    saveState();
    loadReels({ append: false });
  });
});

if (refreshBtn) {
  refreshBtn.addEventListener('click', () => {
    activeReelId = null;
    loadReels({ append: false, refresh: true });
  });
}

// Initial load with state restoration
const savedState = readSavedState();
if (savedState && savedState.category) {
  currentCategory = savedState.category;
  if (savedState.sortMode === 'latest' || savedState.sortMode === 'critical') {
    sortMode = savedState.sortMode;
  }
  document.querySelectorAll('#reels-category-bar .reel-chip[data-category]').forEach((c) => {
    c.classList.toggle('active', c.dataset.category === currentCategory);
  });
}

loadReels({ append: false, restoreFrom: savedState });
