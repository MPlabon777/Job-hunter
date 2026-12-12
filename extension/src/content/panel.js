/*
 * The small Job-Hunter panel shown on application pages. It lives in a shadow root so the
 * employer's CSS cannot break it and it cannot break the employer's page.
 */
(function (root) {
  'use strict';
  if (root.JHPanel) return;

  const CSS = `
    :host { all: initial; }
    .box { position: fixed; right: 16px; bottom: 16px; z-index: 2147483646; width: 340px;
      max-height: 70vh; overflow: auto; background: #fff; color: #111827;
      font: 13px/1.45 system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      border: 1px solid #e5e7eb; border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,.18); }
    .head { display: flex; align-items: center; gap: 8px; padding: 10px 12px;
      border-bottom: 1px solid #f3f4f6; font-weight: 600; }
    .head .dot { width: 8px; height: 8px; border-radius: 50%; background: #2563eb; }
    .head { cursor: move; user-select: none; }
    .head .x, .head .min { background: none; border: 0; font-size: 16px; cursor: pointer;
      color: #6b7280; padding: 0 4px; }
    .head .min { margin-left: auto; }
    .box.collapsed { width: auto; }
    .box.collapsed .body { display: none; }
    .box.collapsed .head { border-bottom: 0; }
    .head .count { font-weight: 400; color: #92400e; }
    .body { padding: 10px 12px; }
    .status { color: #374151; }
    .err { color: #b91c1c; }
    h4 { margin: 10px 0 4px; font-size: 12px; text-transform: uppercase; letter-spacing: .04em;
      color: #6b7280; }
    ul { margin: 0; padding-left: 16px; }
    li { margin: 2px 0; }
    li.need { cursor: pointer; }
    li.need:hover { text-decoration: underline; }
    .badge { display: inline-block; font-size: 11px; padding: 0 6px; border-radius: 999px;
      background: #fef3c7; color: #92400e; margin-left: 4px; }
    .badge.ok { background: #dcfce7; color: #166534; }
    .note { background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: 6px 8px;
      margin-top: 8px; }
    .row { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 10px; }
    button.b { border: 1px solid #d1d5db; background: #fff; border-radius: 8px; padding: 5px 10px;
      cursor: pointer; font: inherit; }
    button.b.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
    .muted { color: #6b7280; font-size: 12px; margin-top: 8px; }
  `;

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'class') n.className = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  }

  // "Why us?: answer" reads badly; a label that already ends a sentence needs no colon.
  const lead = (label) => (/[?:.]$/.test(label) ? `${label} ` : `${label}: `);

  class Panel {
    constructor(actions) {
      this.actions = actions;
      this.host = el('div', { id: 'job-hunter-panel' });
      this.shadow = this.host.attachShadow({ mode: 'open' });
      this.shadow.append(el('style', {}, CSS));
      this.box = el('div', { class: 'box', role: 'dialog', 'aria-label': 'Job-Hunter' });
      this.bodyEl = el('div', { class: 'body' });
      this.countEl = el('span', { class: 'count' });
      this.minBtn = el('button', { class: 'min', title: 'Minimize', 'aria-label': 'Minimize',
        onclick: () => this.setCollapsed(!this.collapsed) }, '–');
      this.head = el('div', { class: 'head' }, el('span', { class: 'dot' }), 'Job-Hunter',
        this.countEl, this.minBtn,
        el('button', { class: 'x', title: 'Close', 'aria-label': 'Close',
          onclick: () => this.close() }, '×'));
      this.box.append(this.head, this.bodyEl);
      this.shadow.append(this.box);
      document.documentElement.append(this.host);
      this.collapsed = false;
      this._draggable();
      // Never sit on top of the field the user is working in: get out of the way.
      this._onFocus = (e) => {
        // While filling, the extension itself focuses fields (to open dropdowns): ignore that.
        if (this.busy || this.collapsed || !e.target || !e.target.getBoundingClientRect) return;
        if (this.covers(e.target)) this.setCollapsed(true);
      };
      document.addEventListener('focusin', this._onFocus, true);
    }

    /** True when the panel overlaps this element on screen. */
    covers(target) {
      const a = this.box.getBoundingClientRect();
      const b = target.getBoundingClientRect();
      return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    }

    setCollapsed(on) {
      this.collapsed = on;
      this.box.classList.toggle('collapsed', on);
      this.minBtn.textContent = on ? '+' : '–';
      this.minBtn.title = on ? 'Expand' : 'Minimize';
      this.minBtn.setAttribute('aria-label', this.minBtn.title);
    }

    /** Drag the panel by its header, to anywhere on screen. */
    _draggable() {
      let start = null;
      this.head.addEventListener('pointerdown', (e) => {
        if (e.target.closest && e.target.closest('button')) return;
        const r = this.box.getBoundingClientRect();
        start = { x: e.clientX, y: e.clientY, left: r.left, top: r.top };
        this.head.setPointerCapture(e.pointerId);
      });
      this.head.addEventListener('pointermove', (e) => {
        if (!start) return;
        const r = this.box.getBoundingClientRect();
        const left = Math.min(Math.max(0, start.left + e.clientX - start.x), innerWidth - r.width);
        const top = Math.min(Math.max(0, start.top + e.clientY - start.y), innerHeight - 40);
        Object.assign(this.box.style, { left: `${left}px`, top: `${top}px`, right: 'auto',
          bottom: 'auto' });
      });
      const stop = () => { start = null; };
      this.head.addEventListener('pointerup', stop);
      this.head.addEventListener('pointercancel', stop);
    }

    close() {
      document.removeEventListener('focusin', this._onFocus, true);
      this.host.remove();
      if (this.actions.onClose) this.actions.onClose();
    }

    _set(...nodes) {
      this.busy = false;
      this.bodyEl.replaceChildren(...nodes.filter(Boolean));
    }

    offer(message) {
      this._set(el('div', { class: 'status' }, message),
        el('div', { class: 'row' },
          el('button', { class: 'b primary', onclick: () => this.actions.run() }, 'Fill this application')));
    }

    progress(message) {
      this._set(el('div', { class: 'status', 'aria-live': 'polite' }, `${message}…`));
      this.busy = true;
    }

    error(message, canRetry = true) {
      this._set(el('div', { class: 'err' }, message),
        canRetry ? el('div', { class: 'row' },
          el('button', { class: 'b', onclick: () => this.actions.run() }, 'Try again')) : null);
    }

    /** The page cleared some answers by re-rendering, and they were put back. */
    restored(n) {
      if (this.restoredEl) this.restoredEl.remove();
      this.restoredEl = el('div', { class: 'status', 'data-jh-restored': String(n) },
        `The page reloaded the form, so ${n} ${n === 1 ? 'answer was' : 'answers were'} put back.`);
      this.bodyEl.append(this.restoredEl);
    }

    result(r) {
      const filled = r.report.filter((x) => x.result === 'filled');
      const kept = r.report.filter((x) => x.result === 'kept');
      this.countEl.textContent = r.needs.length ? `· ${r.needs.length} need you` : '';
      const parts = [];
      parts.push(el('div', { class: 'status' },
        `Filled ${filled.length} field${filled.length === 1 ? '' : 's'}` +
        (r.files.length ? ` and attached ${r.files.length} document${r.files.length === 1 ? '' : 's'}` : '') +
        '. Review the page, then submit it yourself.'));
      if (r.files.length) {
        parts.push(el('h4', {}, 'Documents'));
        parts.push(el('ul', {}, ...r.files.map((f) => el('li', {}, `${f.label}: ${f.filename}`,
          el('span', { class: `badge${f.status === 'approved' ? ' ok' : ''}` },
            f.status === 'approved' ? 'approved' : 'draft')))));
      }
      if (r.general && r.general.length) {
        parts.push(el('h4', {}, `General answers (${r.general.length})`));
        parts.push(el('ul', {}, ...r.general.map((g) => el('li', {
          class: 'need', title: 'Show this field', onclick: () => this.actions.focus(g.name),
        }, `${lead(g.label)}${g.value.length > 90 ? `${g.value.slice(0, 90)}…` : g.value}`))));
      }
      if (r.needs.length) {
        parts.push(el('h4', {}, `Needs you (${r.needs.length})`));
        parts.push(el('ul', {}, ...r.needs.map((n) => el('li', {
          class: 'need', title: 'Show this field', onclick: () => this.actions.focus(n.name),
        }, `${lead(`${n.label || n.name}${n.required ? ' (required)' : ''}`)}${n.reason}`))));
      }
      if (kept.length) {
        parts.push(el('div', { class: 'muted' },
          `Kept what you had typed in ${kept.length} field${kept.length === 1 ? '' : 's'}.`));
      }
      for (const n of r.notes) parts.push(el('div', { class: 'note' }, n));
      const row = el('div', { class: 'row' },
        el('button', { class: 'b', onclick: () => this.actions.run() }, 'Fill again'),
        r.jobId ? el('button', { class: 'b', onclick: () => this.actions.markApplied() },
          'I submitted this') : null,
        el('button', { class: 'b', onclick: () => this.actions.dashboard() }, 'Dashboard'));
      parts.push(row);
      parts.push(el('div', { class: 'muted' }, 'Job-Hunter never submits for you.'));
      this._set(...parts);
    }

    info(message) {
      this._set(el('div', { class: 'status' }, message),
        el('div', { class: 'row' },
          el('button', { class: 'b', onclick: () => this.actions.dashboard() }, 'Dashboard')));
    }
  }

  root.JHPanel = Panel;
})(globalThis);
