/* Stage 7: floating duel notifications (iPhone-style top banners). */
(function () {
  var root = document.getElementById('duelToastRoot');
  if (!root) return;
  var shown = {};
  var dismissed = {};

  function csrf() {
    var el = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : '';
  }

  function removeToast(key) {
    var el = root.querySelector('[data-toast="' + key + '"]');
    if (el) el.remove();
    delete shown[key];
  }

  function showToast(t) {
    var key = t.kind + ':' + t.id;
    if (shown[key] || dismissed[key]) return;
    shown[key] = true;
    var card = document.createElement('div');
    card.className = 'ios-toast';
    card.setAttribute('data-toast', key);
    card.innerHTML =
      '<div class="ios-toast-head"><span class="ios-toast-app">⚔️ Duel</span>' +
      '<span class="ios-toast-time">hozir</span></div>' +
      '<div class="ios-toast-title">' + t.title + '</div>' +
      '<div class="ios-toast-text">' + t.text + '</div>' +
      '<div class="ios-toast-actions"></div>';

    var actions = card.querySelector('.ios-toast-actions');
    function closeBtn() {
      var b = document.createElement('button');
      b.className = 'ios-btn ios-btn-ghost';
      b.textContent = 'Yopish';
      b.onclick = function () { dismissed[key] = true; removeToast(key); };
      actions.appendChild(b);
    }

    if (t.kind === 'invite' || t.kind === 'due') {
      addButton(actions, '✅ Qabul qilish', 'primary', function () { respond(t.id, 'accept'); }, true);
      addButton(actions, '❌ Rad etish', 'danger', function () { respond(t.id, 'decline'); }, true);
      if (t.kind === 'invite') {
        var laterBtn = addButton(actions, '🕐 Keyinroq', '', null, true);
        laterBtn.onclick = function () {
          actions.innerHTML = '';
          var wrap = document.createElement('div');
          wrap.className = 'ios-later';
          wrap.innerHTML =
            '<label>Necha soatdan keyin? <input type="number" min="1" max="24" value="1" class="ios-hours"></label>';
          var send = document.createElement('button');
          send.className = 'ios-btn ios-btn-primary';
          send.textContent = 'Yuborish';
          send.onclick = function () {
            var hours = parseInt(wrap.querySelector('.ios-hours').value, 10) || 0;
            respond(t.id, 'later', hours);
          };
          var back = document.createElement('button');
          back.className = 'ios-btn ios-btn-ghost';
          back.textContent = 'Bekor qilish';
          back.onclick = function () { removeToast(key); delete shown[key]; };
          wrap.appendChild(send);
          wrap.appendChild(back);
          actions.appendChild(wrap);
        };
      }
    } else if (t.kind === 'started') {
      addButton(actions, '▶ O‘ynash', 'primary', function () {
        window.location.href = t.play_url || '/duels/challenge/';
      }, true);
      closeBtn();
    } else {
      closeBtn();
    }
    root.appendChild(card);
    // auto-hide informational toasts after 12s
    if (!t.actions || !t.actions.length) {
      setTimeout(function () { dismissed[key] = true; removeToast(key); }, 12000);
    }
  }

  function addButton(parent, text, kind, onclick, enabled) {
    var b = document.createElement('button');
    b.className = 'ios-btn' + (kind ? ' ios-btn-' + kind : '');
    b.textContent = text;
    if (onclick && enabled) b.onclick = onclick;
    parent.appendChild(b);
    return b;
  }

  function respond(id, action, hours) {
    var body = 'action=' + encodeURIComponent(action);
    if (action === 'later') body += '&hours=' + encodeURIComponent(hours || 1);
    fetch('/duels/challenge/' + id + '/respond/', {
      method: 'POST', credentials: 'same-origin',
      headers: {'X-CSRFToken': csrf(), 'Content-Type': 'application/x-www-form-urlencoded'},
      body: body
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (!data.ok) { alert(data.error || 'Xatolik'); return; }
      dismissed['invite:' + id] = true;
      dismissed['due:' + id] = true;
      removeToast('invite:' + id);
      removeToast('due:' + id);
      if (data.result === 'started' && data.play_url) {
        window.location.href = data.play_url;
      } else if (data.result === 'scheduled') {
        trialInfo('📅 Duel ' + data.scheduled_for + ' ga rejalashtirildi');
      }
    }).catch(function () { alert('Tarmoq xatoligi'); });
  }

  function trialInfo(text) {
    var card = document.createElement('div');
    card.className = 'ios-toast ios-toast-info';
    card.innerHTML = '<div class="ios-toast-text">' + text + '</div>';
    root.appendChild(card);
    setTimeout(function () { card.remove(); }, 6000);
  }

  function poll() {
    fetch('/api/duels/incoming/', {credentials: 'same-origin'})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        (data.toasts || []).forEach(showToast);
      })
      .catch(function () {});
  }

  poll();
  setInterval(poll, 8000);
})();
