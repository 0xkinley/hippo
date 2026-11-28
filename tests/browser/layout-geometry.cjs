// This function runs in the browser. Geometry is measured in CSS pixels.
module.exports = function auditLayout() {
  const failures = [];
  const fail = msg => failures.push(msg);
  const tolerance = 2;
  if (document.documentElement.scrollWidth > innerWidth) {
    fail('page scroll: ' + document.documentElement.scrollWidth + 'px > ' + innerWidth + 'px');
  }
  const modal = document.querySelector('dialog:modal');
  const scope = modal || document;
  const selectors = 'button, a[href], summary, input:not([type=hidden]), select, textarea, [role=button], svg.ui-icon, svg.lucide, svg[data-icon]';
  const name = el => [el.tagName.toLowerCase(), el.id && '#' + el.id,
    ...Array.from(el.classList).slice(0, 2).map(c => '.' + c),
    ' ' + (el.getAttribute('aria-label') || el.name || el.innerText || el.getAttribute('href') || '').trim().replace(/\s+/g, ' ').slice(0, 48)].filter(Boolean).join('');
  function visible(el) {
    if (!el.checkVisibility({visibilityProperty:true, opacityProperty:true}) || !el.getClientRects().length) return false;
    for (let p = el.parentElement; p; p = p.parentElement) {
      if (p.matches('details:not([open])') && !p.querySelector(':scope > summary')?.contains(el)) return false;
    }
    return true;
  }
  function clippedRects(el) {
    let rects = Array.from(el.getClientRects(), r => ({left:r.left, right:r.right, top:r.top, bottom:r.bottom}));
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      const clipX = /auto|scroll|hidden|clip/.test(s.overflowX);
      const clipY = /auto|scroll|hidden|clip/.test(s.overflowY);
      if (!clipX && !clipY) continue;
      const r = p.getBoundingClientRect();
      rects = rects.map(b => ({left:clipX ? Math.max(b.left,r.left) : b.left, right:clipX ? Math.min(b.right,r.right) : b.right,
        top:clipY ? Math.max(b.top,r.top) : b.top, bottom:clipY ? Math.min(b.bottom,r.bottom) : b.bottom}));
    }
    return rects.filter(b => b.right>b.left && b.bottom>b.top);
  }
  const overlap = (a,b) => Math.min(a.right,b.right)-Math.max(a.left,b.left)>tolerance && Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>tolerance;
  const controls = [];
  const canvas = document.createElement('canvas').getContext('2d');
  for (const el of scope.querySelectorAll(selectors)) {
    if (!visible(el)) continue;
    const rects = clippedRects(el);
    if (!rects.length) continue;
    const box = el.getBoundingClientRect(), style = getComputedStyle(el);
    const isIcon = el instanceof SVGElement;
    controls.push({el, rects});
    if (isIcon) {
      const use = el.querySelector('use');
      if (use) {
        const painted = use.getBBox();
        if (!painted.width && !painted.height) fail('empty icon ' + use.getAttribute('href'));
        if (![16,20,24].includes(parseFloat(style.width)) || style.height !== style.width ||
            parseFloat(style.strokeWidth) !== 2 || el.getAttribute('aria-hidden') !== 'true') {
          fail('icon dimensions, stroke or accessible presentation ' + name(el));
        }
      }
      continue;
    }
    if (el.matches('button,[role=button]') && el.querySelector('svg.ui-icon') && !el.innerText.trim() && !el.getAttribute('aria-label')?.trim()) {
      fail('unnamed icon button ' + name(el));
    }
    if (innerWidth < 768) {
      const hits = [box];
      if (el.matches('input[type=checkbox], input[type=radio], input[type=range]')) {
        for (const label of el.labels || []) if (visible(label)) hits.push(label.getBoundingClientRect());
      }
      if (!hits.some(r => r.width >= 43.99 && r.height >= 43.99)) {
        fail('small target ' + name(el) + ' (' + box.width.toFixed(1) + '×' + box.height.toFixed(1) + ')');
      }
    }
    if (el.matches('input,select,textarea')) {
      const text = el.matches('select') ? el.selectedOptions[0]?.text : el.matches('input:not([type]),input:is([type=text],[type=search],[type=email],[type=url],[type=number])')
        ? el.value || el.placeholder : '';
      if (text) {
        canvas.font = style.font;
        const available = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - (el.matches('select') && style.appearance !== 'none' ? 16 : 0);
        if (!el.matches('textarea') && canvas.measureText(text).width > available + tolerance) fail('clipped field ' + name(el) + ' (' + text + ')');
      }
      continue;
    }
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (!node.textContent.trim() || !visible(node.parentElement) || node.parentElement.closest('svg,.sr-only,[hidden]')) continue;
      const range = new Range(); range.selectNodeContents(node);
      if ([...range.getClientRects()].some(r => r.width>0 && r.height>0 &&
          (r.left < box.left-tolerance || r.right > box.right+tolerance || r.top < box.top-tolerance || r.bottom > box.bottom+tolerance))) {
        fail('clipped label ' + name(el)); break;
      }
    }
  }
  for (const [i,a] of controls.entries()) {
    for (const b of controls.slice(i+1)) {
      // Icons inside their own button or summary are one compound control.
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      if (a.rects.some(x => b.rects.some(y => overlap(x,y)))) fail('overlap ' + name(a.el) + ' / ' + name(b.el));
    }
  }
  for (const heading of scope.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
    if (!visible(heading)) continue;
    const box = heading.getBoundingClientRect();
    const words = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT);
    while (words.nextNode()) {
      const node = words.currentNode;
      if (!node.data.trim() || !visible(node.parentElement)) continue;
      const range = new Range();
      range.selectNodeContents(node);
      if ([...range.getClientRects()].some(r => r.width > 0 && (r.left < Math.max(0, box.left) - tolerance ||
          r.right > Math.min(innerWidth, box.right) + tolerance))) {
        fail('clipped heading ' + name(heading));
        break;
      }
    }
  }
  // Header controls (logo, theme picker, Sign out, New project) stay on one row from 768 px up.
  // In local mode the hosted Sign out link is absent, so a stand-in exercises the hosted layout.
  const signout = document.querySelector('.topnav-signout');
  let standIn = null;
  if (signout && !signout.querySelector('a') && innerWidth >= 768) {
    standIn = document.createElement('a'); standIn.href = '#'; standIn.textContent = 'Sign out'; signout.append(standIn);
  }
  if (innerWidth >= 768) {
    const row = ['.topnav > .brand', '.topnav > .theme-choice', '.topnav-signout > a', '.topnav > .new-study']
      .map(s => document.querySelector(s)).filter(el => el && visible(el)).map(el => [el, el.getBoundingClientRect()]);
    const mid = r => (r.top + r.bottom) / 2;
    for (const [el, r] of row) if (Math.abs(mid(r) - mid(row[0][1])) > 6) fail('header control wrapped to a new row: ' + name(el));
  }
  if (standIn) standIn.remove();
  const stages = Array.from(scope.querySelectorAll('.lc-level-map li'), li => {
    const label = li.querySelector('a > span:not(.lc-sticker):last-of-type, .lc-locked-node > span:not(.lc-sticker):last-of-type');
    if (!label) return null;
    const range = new Range(); range.selectNodeContents(label);
    return {name:label.textContent, lines:[...range.getClientRects()]};
  }).filter(Boolean);
  for (const [i,a] of stages.entries()) for (const b of stages.slice(i+1)) {
    if (a.lines.some(x => b.lines.some(y => Math.min(x.bottom,y.bottom)>Math.max(x.top,y.top) &&
        Math.min(x.right,y.right)+1 >= Math.max(x.left,y.left)))) fail('stage labels touch: ' + a.name + ' / ' + b.name);
  }
  return [...new Set(failures)];
};
