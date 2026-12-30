(function () {
  const root = document.documentElement;
  const themeButton = document.querySelector('[data-theme-toggle]');
  function syncThemeIcon() {
    if (themeButton) themeButton.title = root.dataset.theme === 'dark' ? 'Yorug‘ mavzuni yoqish' : 'Qorong‘i mavzuni yoqish';
  }
  syncThemeIcon();
  if (themeButton) themeButton.addEventListener('click', function () {
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem('sdc-theme', root.dataset.theme); } catch (e) {}
    syncThemeIcon();
  });

  const sidebar = document.getElementById('sidebar');
  document.querySelectorAll('[data-sidebar-open]').forEach(function (button) {
    button.addEventListener('click', function () { document.body.classList.add('sidebar-open'); });
  });
  document.querySelectorAll('[data-sidebar-close]').forEach(function () {
    document.body.classList.remove('sidebar-open');
  });
  // Teacher extra section: role = teacher reveal subjects + optional class.
  document.querySelectorAll('select[name="role"]').forEach(function (select) {
    var targets = [];
    ['id_subjects', 'id_class_group'].forEach(function (id) {
      var el = document.getElementById(id);
      var wrap = el ? el.closest('.field') : null;
      if (wrap) targets.push(wrap);
      if (el && el.type === 'checkbox') { /* multiple checkboxes share id via labels */ }
    });
    // CheckboxSelectMultiple renders many inputs; toggle their common container too.
    document.querySelectorAll('input[name="subjects"]').forEach(function (input) {
      var wrap = input.closest('.field');
      if (wrap && targets.indexOf(wrap) === -1) targets.push(wrap);
    });
    function sync() {
      var show = select.value === 'teacher';
      targets.forEach(function (wrap) { wrap.style.display = show ? '' : 'none'; });
    }
    select.addEventListener('change', sync);
    sync();
  });
  // Close the mobile sidebar after tapping a nav link.
  document.querySelectorAll('.main-nav .nav-item').forEach(function (link) {
    link.addEventListener('click', function () { document.body.classList.remove('sidebar-open'); });
  });
  document.querySelectorAll('[data-dismiss-message]').forEach(function (button) {
    button.addEventListener('click', function () { button.parentElement.remove(); });
  });
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });
  // Confirm buttons inside ordinary forms as well (including exam submit).
  document.querySelectorAll('button[type=submit][data-confirm]').forEach(function (button) {
    button.addEventListener('click', function (event) {
      if (!button.dataset.auto && !window.confirm(button.dataset.confirm)) event.preventDefault();
    });
  });

  const offlineWarning = document.querySelector('[data-offline-warning]');
  function syncOnlineState() {
    if (offlineWarning) offlineWarning.style.display = navigator.onLine ? 'none' : 'flex';
  }
  window.addEventListener('online', syncOnlineState);
  window.addEventListener('offline', syncOnlineState);
  syncOnlineState();

  // Lightweight exam timer, local backup and server autosave. No framework needed.
  const examRoot = document.querySelector('[data-exam-timer]');
  if (!examRoot) return;
  const form = document.querySelector('[data-exam-form]') || examRoot.closest('form');
  if (!form) return;
  const deadline = Number(examRoot.dataset.deadlineTimestamp) * 1000;
  const timer = examRoot.querySelector('[data-timer-value]');
  const attemptId = examRoot.dataset.attemptId;
  const examId = examRoot.dataset.examId;
  const csrf = form.querySelector('[name=csrfmiddlewaretoken]');
  const storageKey = 'sdc-exam-' + examId + '-' + attemptId;
  let lastTabEvent = 0;
  let submitting = false;

  function updateTimer() {
    const remaining = Math.max(0, deadline - Date.now());
    const minutes = Math.floor(remaining / 60000);
    const seconds = Math.floor((remaining % 60000) / 1000);
    if (timer) timer.textContent = String(minutes).padStart(2, '0') + ':' + String(seconds).padStart(2, '0');
    if (remaining <= 0 && !submitting) {
      submitting = true;
      clearInterval(interval);
      const submit = form.querySelector('[name=action][value=submit]');
      if (submit) { submit.dataset.auto = 'true'; submit.click(); }
    }
  }
  const interval = setInterval(updateTimer, 1000);
  updateTimer();

  function saveLocal() {
    const data = {};
    form.querySelectorAll('input[type=radio]:checked, input[type=checkbox]:checked').forEach(function (input) {
      const key = input.name;
      if (!data[key]) data[key] = [];
      data[key].push(input.value);
    });
    form.querySelectorAll('input[type=text], textarea').forEach(function (input) { data[input.name] = input.value; });
    try { localStorage.setItem(storageKey, JSON.stringify(data)); } catch (e) {}
  }
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (saved) Object.keys(saved).forEach(function (name) {
      const values = Array.isArray(saved[name]) ? saved[name] : [saved[name]];
      form.querySelectorAll('[name="' + name + '"]').forEach(function (input) {
        if (input.type === 'radio' || input.type === 'checkbox') input.checked = values.includes(input.value);
        else input.value = saved[name];
      });
    });
  } catch (e) {}

  function serverSave() {
    if (submitting || !csrf || !window.FormData) return;
    const body = new URLSearchParams(new FormData(form));
    body.set('attempt', attemptId);
    fetch('/exams/' + examId + '/autosave/', {
      method: 'POST', credentials: 'same-origin',
      headers: {'X-CSRFToken': csrf.value},
      body: body.toString(),
    }).catch(function () { /* local backup remains available offline */ });
  }
  form.addEventListener('input', saveLocal);
  form.addEventListener('change', saveLocal);
  window.addEventListener('beforeunload', saveLocal);
  window.addEventListener('online', serverSave);
  setInterval(serverSave, 15000);
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) {
      saveLocal();
      serverSave();
      if (csrf && Date.now() - lastTabEvent > 10000) {
        lastTabEvent = Date.now();
        fetch('/exams/' + examId + '/events/', {method: 'POST', headers: {'X-CSRFToken': csrf.value, 'Content-Type': 'application/x-www-form-urlencoded'}, body: 'attempt=' + encodeURIComponent(attemptId) + '&event=tab_switch', credentials: 'same-origin'}).catch(function () {});
      }
    }
  });
})();

  // ---- Platform texts modals (announcement + terms) ----
  (function () {
    function showModal(id) {
      var m = document.getElementById(id);
      if (m) { m.hidden = false; document.body.style.overflow = 'hidden'; }
    }
    function hideModal(m) {
      if (m) m.hidden = true;
      if (!document.querySelector('.modal-overlay:not([hidden])')) document.body.style.overflow = '';
    }
    function csrfToken() {
      var el = document.querySelector('input[name="csrfmiddlewaretoken"]');
      return el ? el.value : '';
    }
    function acknowledge(kind, modal) {
      var token = csrfToken();
      if (!token) { hideModal(modal); return; }
      fetch('/platform-texts/ack/', {
        method: 'POST', credentials: 'same-origin',
        headers: {'X-CSRFToken': token, 'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'kind=' + encodeURIComponent(kind)
      }).then(function () { hideModal(modal); }).catch(function () { hideModal(modal); });
    }
    // Auto-open: terms first (must accept), then announcement.
    var terms = document.getElementById('termsModal');
    var announcement = document.getElementById('announcementModal');
    if (terms && terms.querySelector('[data-ack-modal="terms"]')) {
      showModal('termsModal');
    } else if (announcement) {
      showModal('announcementModal');
    }
    document.querySelectorAll('[data-ack-modal]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var modal = btn.closest('.modal-overlay');
        acknowledge(btn.getAttribute('data-ack-modal'), modal);
        // After terms accepted, announcement (if pending) opens next.
        if (btn.getAttribute('data-ack-modal') === 'terms' && announcement) {
          setTimeout(function () { showModal('announcementModal'); }, 150);
        }
      });
    });
    document.querySelectorAll('[data-close-modal]').forEach(function (btn) {
      btn.addEventListener('click', function () { hideModal(btn.closest('.modal-overlay')); });
    });
    document.querySelectorAll('[data-open-terms]').forEach(function (link) {
      link.addEventListener('click', function (e) {
        e.preventDefault();
        showModal('termsModal');
        if (link.getAttribute('data-open-terms') === 'privacy') {
          setTimeout(function () {
            var sec = document.getElementById('privacySection');
            if (sec) sec.scrollIntoView({behavior: 'smooth', block: 'start'});
          }, 50);
        }
      });
    });
    document.querySelectorAll('.modal-overlay').forEach(function (m) {
      m.addEventListener('click', function (e) {
        // Clicking the backdrop closes only read-only (non-ack) modals.
        if (e.target === m && !m.querySelector('[data-ack-modal]')) hideModal(m);
      });
    });
  })();

/* Stage 7: load floating duel notifications */
(function () {
  if (!document.getElementById('duelToastRoot')) return;
  var s = document.createElement('script');
  s.src = '/static/js/duel_toasts.js';
  document.body.appendChild(s);
})();
