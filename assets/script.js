function countDescendants(commentEl) {
  var ch = commentEl.querySelector(':scope > .comment-inner > .comment-content > .children');
  return ch ? ch.querySelectorAll('.comment').length : 0;
}

function toggleComment(el) {
  var c = el.closest('.comment');
  c.classList.toggle('collapsed');
  var btn = c.querySelector(':scope > .comment-inner > .comment-content > .comment-head .collapse-toggle');
  if (!btn) return;
  if (c.classList.contains('collapsed')) {
    var n = countDescendants(c);
    btn.textContent = n ? '[+] ' + n + (n === 1 ? ' child' : ' children') : '[+]';
  } else {
    btn.textContent = '[\u2013]';
  }
}

function collapseAll() {
  document.querySelectorAll('.comment').forEach(function (c) {
    c.classList.add('collapsed');
    var btn = c.querySelector(':scope > .comment-inner > .comment-content > .comment-head .collapse-toggle');
    if (!btn) return;
    var n = countDescendants(c);
    btn.textContent = n ? '[+] ' + n + (n === 1 ? ' child' : ' children') : '[+]';
  });
}

function expandAll() {
  document.querySelectorAll('.comment').forEach(function (c) {
    c.classList.remove('collapsed');
    var btn = c.querySelector(':scope > .comment-inner > .comment-content > .comment-head .collapse-toggle');
    if (btn) btn.textContent = '[\u2013]';
  });
}

function initSearch(toolbar) {
  var wrapper = document.createElement('span');
  wrapper.style.display = 'flex';
  wrapper.style.alignItems = 'center';
  wrapper.style.gap = '4px';
  wrapper.innerHTML = '<input type="text" id="comment-search" placeholder="Search comments\u2026"><span id="search-count"></span>';
  toolbar.prepend(wrapper);
  var input = document.getElementById('comment-search');
  var timer;
  input.addEventListener('input', function () {
    clearTimeout(timer);
    timer = setTimeout(function () { searchComments(input.value); }, 250);
  });
}

function searchComments(query) {
  var all = document.querySelectorAll('.comment');
  var countEl = document.getElementById('search-count');
  var hits = 0;
  all.forEach(function (c) { c.classList.remove('search-hit'); });
  if (!query || query.length < 2) {
    countEl.textContent = '';
    return;
  }
  var q = query.toLowerCase();
  all.forEach(function (c) {
    var body = c.querySelector(':scope > .comment-inner > .comment-content > .comment-body');
    if (!body || body.textContent.toLowerCase().indexOf(q) === -1) return;
    c.classList.add('search-hit');
    hits++;
    var p = c.parentElement;
    while (p) {
      var ancestor = p.closest('.comment');
      if (ancestor && ancestor.classList.contains('collapsed')) {
        ancestor.classList.remove('collapsed');
        var btn = ancestor.querySelector(':scope > .comment-inner > .comment-content > .comment-head .collapse-toggle');
        if (btn) btn.textContent = '[\u2013]';
      }
      p = ancestor ? ancestor.parentElement : null;
    }
  });
  countEl.textContent = hits + ' match' + (hits !== 1 ? 'es' : '');
}

function parseScore(text) {
  var s = text.replace(/pts?/gi, '').trim();
  if (s.indexOf('k') !== -1) return parseFloat(s) * 1000;
  return parseInt(s, 10) || 0;
}

function initScoreFilter(toolbar) {
  var sel = document.createElement('select');
  sel.id = 'score-filter';
  sel.innerHTML = '<option value="-99999">All scores</option><option value="1">\u2265 1</option><option value="5">\u2265 5</option><option value="10">\u2265 10</option><option value="50">\u2265 50</option><option value="100">\u2265 100</option>';
  sel.addEventListener('change', function () { filterByScore(parseInt(this.value, 10)); });
  toolbar.appendChild(sel);
}

function filterByScore(min) {
  document.querySelectorAll('.comment').forEach(function (c) {
    var el = c.querySelector(':scope > .comment-inner > .comment-content > .comment-head .score');
    if (!el) return;
    c.style.display = parseScore(el.textContent) >= min ? '' : 'none';
  });
}

function toLocalTimeCells() {
  document.querySelectorAll('.saved-local[data-ts]').forEach(function (el) {
    var ts = parseInt(el.getAttribute('data-ts'), 10);
    if (!ts) return;
    var dt = new Date(ts * 1000);
    el.textContent = dt.toLocaleString(undefined, {
      year: '2-digit',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit'
    });
  });
}

function sortGroupTable(table, key, dir) {
  var colMap = { title: 0, author: 1, score: 2, comments: 3, saved: 4 };
  var idx = colMap[key];
  var body = table.querySelector('tbody');
  var rows = Array.from(body.querySelectorAll('tr'));
  rows.sort(function (a, b) {
    var av = (a.children[idx].getAttribute('data-sort') || a.children[idx].textContent).trim();
    var bv = (b.children[idx].getAttribute('data-sort') || b.children[idx].textContent).trim();
    var an = Number(av), bn = Number(bv);
    var cmp;
    if (!Number.isNaN(an) && !Number.isNaN(bn)) cmp = an - bn;
    else cmp = av.localeCompare(bv, undefined, { sensitivity: 'base' });
    return dir === 'asc' ? cmp : -cmp;
  });
  rows.forEach(function (r) { body.appendChild(r); });
}

function initIndexPage() {
  if (!document.body.classList.contains('index-page')) return;
  toLocalTimeCells();
  document.querySelectorAll('.group-toggle').forEach(function (btn) {
    btn.addEventListener('click', function () {
      btn.closest('.index-group').classList.toggle('collapsed');
    });
  });

  document.querySelectorAll('.index-table.sortable th[data-key]').forEach(function (th) {
    th.addEventListener('click', function () {
      var key = th.getAttribute('data-key');
      var table = th.closest('table');
      var dir = th.getAttribute('data-dir') === 'asc' ? 'desc' : 'asc';
      th.setAttribute('data-dir', dir);
      sortGroupTable(table, key, dir);
    });
  });

  var input = document.getElementById('index-search');
  if (!input) return;
  input.addEventListener('input', function () {
    var q = input.value.trim().toLowerCase();
    document.querySelectorAll('.index-group').forEach(function (group) {
      var visible = 0;
      group.querySelectorAll('tbody tr').forEach(function (tr) {
        var title = tr.children[0].textContent.toLowerCase();
        var show = !q || title.indexOf(q) !== -1;
        tr.style.display = show ? '' : 'none';
        if (show) visible++;
      });
      group.style.display = visible ? '' : 'none';
    });
  });
}

document.addEventListener('click', function (e) {
  var sp = e.target.closest('.md-spoiler-text');
  if (sp) sp.classList.toggle('revealed');
});

document.addEventListener('keydown', function (e) {
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
  if (e.key === '/' || (e.key === 'f' && (e.ctrlKey || e.metaKey))) {
    var s = document.getElementById('comment-search') || document.getElementById('index-search');
    if (s) {
      e.preventDefault();
      s.focus();
    }
  }
});

document.addEventListener('DOMContentLoaded', function () {
  var toolbar = document.querySelector('.toolbar');
  if (toolbar) {
    initSearch(toolbar);
    initScoreFilter(toolbar);
  }
  initIndexPage();
});