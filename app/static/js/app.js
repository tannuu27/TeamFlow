/* ═══════════════════════════════════════════════════════════════
   TeamFlow – Main JavaScript
   Theme · badges · animated counters · progress reveals
   ═══════════════════════════════════════════════════════════════ */

document.addEventListener('DOMContentLoaded', function () {

  // ── Theme Toggle ──────────────────────────────
  const themeToggle = document.getElementById('themeToggle');
  const themeIcon   = document.getElementById('themeIcon');
  const html        = document.documentElement;

  function applyTheme(theme) {
    html.setAttribute('data-theme', theme);
    localStorage.setItem('tf-theme', theme);
    if (themeIcon) {
      themeIcon.className = theme === 'dark' ? 'bi bi-sun-fill' : 'bi bi-moon-stars-fill';
    }
  }

  applyTheme(localStorage.getItem('tf-theme') || 'light');
  themeToggle && themeToggle.addEventListener('click', () => {
    applyTheme(html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  });

  // ── Sidebar mobile toggle ─────────────────────
  const sidebar  = document.getElementById('sidebar');
  const overlay  = document.getElementById('sidebarOverlay');
  const openBtn  = document.getElementById('sidebarOpen');
  const closeBtn = document.getElementById('sidebarClose');

  const openSidebar  = () => { sidebar?.classList.add('open');    overlay?.classList.add('open');    };
  const closeSidebar = () => { sidebar?.classList.remove('open'); overlay?.classList.remove('open'); };

  openBtn  && openBtn.addEventListener('click', openSidebar);
  closeBtn && closeBtn.addEventListener('click', closeSidebar);
  overlay  && overlay.addEventListener('click', closeSidebar);

  // ── Notification Bell ─────────────────────────
  const notifBadge = document.getElementById('notifBadge');
  const markAllBtn = document.getElementById('markAllRead');

  function fetchUnreadCount() {
    fetch('/notifications/unread_count')
      .then(r => r.json())
      .then(data => {
        if (!notifBadge) return;
        if (data.count > 0) {
          notifBadge.textContent = data.count > 99 ? '99+' : data.count;
          notifBadge.style.display = 'flex';
        } else {
          notifBadge.style.display = 'none';
        }
      })
      .catch(() => {});
  }

  fetchUnreadCount();
  setInterval(fetchUnreadCount, 30000);

  const notifBtn = document.getElementById('notifBtn');
  notifBtn && notifBtn.addEventListener('click', function () {
    setTimeout(() => {
      fetch('/notifications/mark_read', { method: 'POST' })
        .then(() => { if (notifBadge) notifBadge.style.display = 'none'; })
        .catch(() => {});
    }, 600);
  });

  markAllBtn && markAllBtn.addEventListener('click', function () {
    fetch('/notifications/mark_read', { method: 'POST' })
      .then(() => {
        if (notifBadge) notifBadge.style.display = 'none';
        const list = document.getElementById('notifList');
        if (list) list.innerHTML = '<div class="notif-empty">No new notifications</div>';
        document.querySelectorAll('.notif-dot').forEach(el => el.remove());
        document.querySelectorAll('.notif-unread').forEach(el => el.classList.remove('notif-unread'));
      });
  });

  // ── Message Badge ─────────────────────────────
  const msgBadge = document.getElementById('msgBadge');

  function fetchUnreadMessages() {
    fetch('/messages/unread_count')
      .then(r => r.json())
      .then(data => {
        if (!msgBadge) return;
        if (data.count > 0) {
          msgBadge.textContent = data.count > 99 ? '99+' : data.count;
          msgBadge.style.display = 'flex';
        } else {
          msgBadge.style.display = 'none';
        }
      })
      .catch(() => {});
  }

  fetchUnreadMessages();
  setInterval(fetchUnreadMessages, 20000);

  // ── Animated stat counters ────────────────────
  function animateCounters() {
    document.querySelectorAll('.stat-value').forEach(el => {
      const target = parseInt(el.textContent.replace(/\D/g, ''), 10);
      if (isNaN(target) || el.dataset.counted) return;
      el.dataset.counted = '1';
      const duration = 900;
      const start    = performance.now();
      function tick(now) {
        const t = Math.min((now - start) / duration, 1);
        const eased = 1 - Math.pow(1 - t, 3);
        el.textContent = Math.round(target * eased).toLocaleString();
        if (t < 1) requestAnimationFrame(tick);
        else el.textContent = target.toLocaleString();
      }
      requestAnimationFrame(tick);
    });
  }
  animateCounters();

  // ── Animated progress bar fills (width transition + shimmer) ──
  function animateProgressBars() {
    document.querySelectorAll('.progress-bar').forEach(bar => {
      const target = bar.style.width;
      if (!target || target === '0%') return;
      bar.style.width = '0%';
      requestAnimationFrame(() => {
        requestAnimationFrame(() => { bar.style.width = target; });
      });
    });
  }
  animateProgressBars();

  // ── Scroll reveal (fadeSlideUp for below-the-fold sections) ──
  const revealables = document.querySelectorAll(
    '.section-card, .project-mini, .audit-entry, .broadcast-item, .notif-item'
  );
  if ('IntersectionObserver' in window && revealables.length) {
    revealables.forEach(el => {
      if (el.getBoundingClientRect().top > window.innerHeight) {
        el.style.opacity = '0';
        el.style.transform = 'translateY(22px)';
        el.style.transition = 'opacity .55s cubic-bezier(.22,1,.36,1), transform .55s cubic-bezier(.22,1,.36,1)';
      }
    });
    const io = new IntersectionObserver(entries => {
      entries.forEach((entry, i) => {
        if (entry.isIntersecting) {
          setTimeout(() => {
            entry.target.style.opacity = '1';
            entry.target.style.transform = 'translateY(0)';
          }, i * 70);
          io.unobserve(entry.target);
        }
      });
    }, { threshold: .12 });
    revealables.forEach(el => {
      if (el.style.opacity === '0') io.observe(el);
    });
  }

  // ── Auto-dismiss flash alerts ─────────────────
  setTimeout(() => {
    document.querySelectorAll('.alert.show').forEach(el => {
      try { bootstrap.Alert.getOrCreateInstance(el).close(); } catch(e) {}
    });
  }, 5000);

  // ── Bootstrap Tooltips ────────────────────────
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
    new bootstrap.Tooltip(el);
  });

});
