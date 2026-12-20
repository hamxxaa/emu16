// Breadboard page interaction. PARTS, NETPARTS and NETCOLOR are injected by gen_breadboard.py.
//   hover / tap a part   -> the part, every wire on its nets and every part it connects to are highlighted;
//                           the info panel lists its pins
//   hover / tap a wire   -> that net and every part on it are highlighted
//   click / tap          -> keeps the selection until clicked again, Esc, or a click on empty board
(function () {
  var sheet = document.getElementById('sheet');
  var info = document.getElementById('info');
  var idle = info.innerHTML;
  var pinned = null;

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }
  function swatch(net) { return '<span class="sw" style="background:' + (NETCOLOR[net] || '#777') + '"></span>'; }
  function refsLink(refs, limit) {
    if (!refs.length) return '<span class="dim">no other parts</span>';
    var shown = limit && refs.length > limit ? refs.slice(0, limit) : refs;
    var html = shown.map(function (r) { return '<button type="button" class="ref" data-goto="' + esc(r) + '">' + esc(r) + '</button>'; }).join(' ');
    if (shown.length < refs.length) html += ' <span class="dim">+' + (refs.length - shown.length) + ' more</span>';
    return html;
  }

  function clear() {
    sheet.classList.remove('focus');
    sheet.querySelectorAll('.hl,.hlbig,.hl2,.sel').forEach(function (e) { e.classList.remove('hl', 'hlbig', 'hl2', 'sel'); });
    info.innerHTML = idle;
  }

  function markRefs(refs, cls) {
    refs.forEach(function (r) {
      sheet.querySelectorAll('[data-ref="' + r + '"]').forEach(function (e) { e.classList.add(cls); });
    });
  }

  // Supply nets (GND, +3V3, ...) reach most parts; their wires stay visible but softer, and the parts on
  // them are not lit, so a part's own signal connections stand out.
  var BIG = 8;
  function big(net) { return (NETPARTS[net] || []).length > BIG; }

  function showPart(ref) {
    var p = PARTS[ref];
    clear();
    if (!p) return;
    sheet.classList.add('focus');
    sheet.querySelectorAll('.w').forEach(function (w) {
      var n = w.getAttribute('data-net');
      if (p.n.indexOf(n) >= 0) w.classList.add(big(n) ? 'hlbig' : 'hl');
    });
    var others = {};
    p.p.forEach(function (row) { if (!big(row[2])) row[3].forEach(function (r) { others[r] = 1; }); });
    markRefs(Object.keys(others), 'hl2');
    markRefs([ref], 'sel');
    var rows = p.p.map(function (row) {
      return '<tr><td class="m">' + esc(row[1]) + '</td><td class="m">' + swatch(row[2]) + esc(row[2]) + '</td><td>' + refsLink(row[3], 6) + '</td></tr>';
    }).join('');
    info.innerHTML = '<div class="info-k">Part</div><div class="info-t">' + esc(p.t) + '</div>' +
      '<p class="info-d">' + esc(p.d) + '</p>' +
      (rows ? '<table class="info-tbl"><tr><th>Pin</th><th>Net</th><th>Connected to</th></tr>' + rows + '</table>' : '');
  }

  function showNet(net) {
    clear();
    if (!net) return;
    sheet.classList.add('focus');
    sheet.querySelectorAll('.w').forEach(function (w) { if (w.getAttribute('data-net') === net) w.classList.add('hl'); });
    var refs = NETPARTS[net] || [];
    markRefs(refs, 'hl2');
    info.innerHTML = '<div class="info-k">Net</div><div class="info-t">' + swatch(net) + esc(net) + '</div>' +
      '<p class="info-d">Parts on this net:</p><div class="info-refs">' + refsLink(refs) + '</div>';
  }

  function show(sel) {
    if (!sel) clear();
    else if (sel.kind === 'part') showPart(sel.id);
    else showNet(sel.id);
  }
  function same(a, b) { return a && b && a.kind === b.kind && a.id === b.id; }
  function hover(sel) { if (!pinned) show(sel); }
  function toggle(sel) { pinned = same(pinned, sel) ? null : sel; show(pinned); }

  function target(el) {
    var w = el.closest('.w');
    if (w) return { kind: 'net', id: w.getAttribute('data-net') };
    var p = el.closest('[data-ref]');
    if (p && PARTS[p.getAttribute('data-ref')]) return { kind: 'part', id: p.getAttribute('data-ref') };
    return null;
  }

  var last = null;
  sheet.addEventListener('pointerover', function (e) {
    var t = target(e.target);
    if (same(t, last)) return;
    last = t;
    hover(t);
  });
  sheet.addEventListener('pointerleave', function () { last = null; hover(null); });
  sheet.addEventListener('click', function (e) {
    var t = target(e.target);
    if (t) toggle(t); else { pinned = null; show(null); }
  });

  info.addEventListener('click', function (e) {
    var b = e.target.closest('[data-goto]');
    if (b) { pinned = { kind: 'part', id: b.getAttribute('data-goto') }; show(pinned); }
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { pinned = null; show(null); } });

  document.querySelectorAll('.legend button,tr[data-net]').forEach(function (b) {
    b.addEventListener('mouseenter', function () { hover({ kind: 'net', id: b.getAttribute('data-net') }); });
    b.addEventListener('mouseleave', function () { hover(null); });
  });
  document.querySelectorAll('.legend button').forEach(function (b) {
    b.addEventListener('click', function () { toggle({ kind: 'net', id: b.getAttribute('data-net') }); });
  });

  var KEY = 'emu16-bb-done', done = {};
  try { done = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { done = {}; }
  document.querySelectorAll('tr[data-net] input[type=checkbox]').forEach(function (cb) {
    var tr = cb.closest('tr');
    cb.checked = !!done[cb.id];
    tr.classList.toggle('done', cb.checked);
    cb.addEventListener('change', function () {
      done[cb.id] = cb.checked;
      tr.classList.toggle('done', cb.checked);
      try { localStorage.setItem(KEY, JSON.stringify(done)); } catch (e) {}
    });
  });
})();
