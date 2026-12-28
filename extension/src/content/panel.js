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
    button.b:disabled { opacity: .55; cursor: default; }
    button.link { background: none; border: 0; padding: 0; color: #2563eb; cursor: pointer;
      font: inherit; font-size: 12px; }
    .box.collapsed .match { display: none; }
    .match { padding: 10px 12px; border-bottom: 1px solid #f3f4f6; }
    .match:empty { display: none; }
    .fit { display: flex; align-items: center; gap: 10px; }
    .score { font-size: 20px; font-weight: 700; }
    .score.high { color: #166534; } .score.mid { color: #92400e; } .score.low { color: #6b7280; }
    .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
    .chip { border: 1px solid #e5e7eb; background: #f9fafb; border-radius: 999px;
      padding: 1px 8px; font: inherit; font-size: 12px; color: #374151; }
    button.chip { cursor: pointer; border-style: dashed; border-color: #d97706; }
    button.chip:hover { background: #fffbeb; }
    .chip.ok { background: #f0fdf4; border-color: #bbf7d0; color: #166534; }
    .bar { height: 5px; border-radius: 999px; background: #f3f4f6; margin: 6px 0; }
    .bar i { display: block; height: 100%; border-radius: 999px; background: #2563eb; }
    .q { border-top: 1px solid #f3f4f6; padding: 8px 0; }
    .q .label { cursor: pointer; }
    .q .label:hover { text-decoration: underline; }
    .q .why { color: #6b7280; font-size: 12px; }
    .q input, .q select, .q textarea { width: 100%; box-sizing: border-box; margin-top: 4px;
      padding: 5px 7px; border: 1px solid #d1d5db; border-radius: 8px; font: inherit;
      background: #fff; color: inherit; }
    .q .done { color: #166534; font-size: 12px; }
    .muted { color: #6b7280; font-size: 12px; margin-top: 8px; }
  `;

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'class') n.className = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else if (k === 'style') n.style.cssText = v; // the page's CSP may refuse a style attribute
      else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  }

  // "Why us?: answer" reads badly; a label that already ends a sentence needs no colon.
  const lead = (label) => (/[?:.]$/.test(label) ? `${label} ` : `${label}: `);

  const LEVEL = { highly_relevant: ['high', 'Strong match'], moderately_relevant: ['mid', 'Fair match'],
    low_relevance: ['low', 'Weak match'], rejected: ['low', 'Breaks one of your rules'] };

  class Panel {
    constructor(actions) {
      this.actions = actions;
      this.host = el('div', { id: 'job-hunter-panel' });
      this.shadow = this.host.attachShadow({ mode: 'open' });
      this.shadow.append(el('style', {}, CSS));
      this.box = el('div', { class: 'box', role: 'dialog', 'aria-label': 'Job-Hunter' });
      this.bodyEl = el('div', { class: 'body' });
      this.matchEl = el('div', { class: 'match' });
      this.editors = new Map(); // field name -> the control in the panel that answers it
      this.drafts = new Map();
      this.countEl = el('span', { class: 'count' });
      this.minBtn = el('button', { class: 'min', title: 'Minimize', 'aria-label': 'Minimize',
        onclick: () => this.setCollapsed(!this.collapsed) }, '–');
      this.head = el('div', { class: 'head' }, el('span', { class: 'dot' }), 'Job-Hunter',
        this.countEl, this.minBtn,
        el('button', { class: 'x', title: 'Close', 'aria-label': 'Close',
          onclick: () => this.close() }, '×'));
      this.box.append(this.head, this.matchEl, this.bodyEl);
      this.shadow.append(this.box);
      document.documentElement.append(this.host);
      this.collapsed = false;
      this._draggable();
      // Never sit on top of the field the user is working in: get out of the way.
      this._onFocus = (e) => {
        // While filling, the extension itself focuses fields (to open dropdowns): ignore that.
        if (this.busy || this.collapsed || !e.target || !e.target.getBoundingClientRect) return;
        if (this.covers(e.target)) { this.setCollapsed(true); this.tucked = true; }
      };
      // It tucked itself away for a field; come back once the user has left the fields.
      this._onBlur = () => setTimeout(() => {
        if (this.tucked && document.activeElement === document.body) this.setCollapsed(false);
      }, 150);
      document.addEventListener('focusin', this._onFocus, true);
      document.addEventListener('focusout', this._onBlur, true);
    }

    /** True when the panel overlaps this element on screen. */
    covers(target) {
      const a = this.box.getBoundingClientRect();
      const b = target.getBoundingClientRect();
      return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    }

    setCollapsed(on) {
      this.collapsed = on;
      this.tucked = false;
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
      document.removeEventListener('focusout', this._onBlur, true);
      this.host.remove();
      if (this.actions.onClose) this.actions.onClose();
    }

    _set(...nodes) {
      this.busy = false;
      // What the user typed here but has not saved survives a refill of the page.
      for (const [name, i] of this.editors) if (i.value.trim()) this.drafts.set(name, i.value);
      this.editors = new Map();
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

    // ---- the match card -------------------------------------------------------------------

    /** On a job posting: nothing is read or sent until the user clicks. */
    offerMatch() {
      this._set(el('div', { class: 'status' }, 'How well does this job fit you?'),
        el('div', { class: 'row' }, el('button', { class: 'b primary',
          onclick: () => this.actions.checkMatch() }, 'Check my match')));
    }

    /** Score, skills found and missing keywords. m.added: skills confirmed since the resume. */
    match(m) {
      const [level, words] = LEVEL[m.category] || LEVEL.low_relevance;
      const total = m.matched.length + m.missing.length;
      const parts = [el('div', { class: 'fit' },
        el('span', { class: `score ${level}` }, m.score == null ? '–' : `${m.score}%`),
        el('span', {}, words, el('div', { class: 'muted', style: 'margin: 0' }, total
          ? `${m.matched.length} of ${total} skills in the posting are in your profile`
          : 'This page names no specific skills')))];
      for (const d of [...m.disqualifiers, ...m.warnings]) parts.push(el('div', { class: 'note' }, d));
      if (m.missing.length) {
        parts.push(el('h4', {}, 'Missing keywords'));
        parts.push(el('div', { class: 'chips' }, ...m.missing.map((s) => el('button', {
          class: 'chip', title: 'Do you have this skill?', onclick: () => this._confirmSkill(s),
        }, `+ ${s}`))));
      }
      this.confirmEl = el('div', { 'aria-live': 'polite' });
      parts.push(this.confirmEl);
      if (m.matched.length) {
        parts.push(el('details', {}, el('summary', { class: 'muted' }, 'Skills you have'),
          el('div', { class: 'chips' }, ...m.matched.map((s) => el('span', { class: 'chip ok' }, s)))));
      }
      const row = [];
      if (m.added && m.added.length) {
        row.push(el('button', { class: 'b primary', onclick: () => this.actions.rebuild() },
          `Update my resume with ${m.added.join(', ')}`));
      }
      row.push(m.saved ? el('span', { class: 'badge ok' }, 'Saved')
        : el('button', { class: 'b', onclick: () => this.actions.saveJob() }, 'Save job'));
      parts.push(el('div', { class: 'row' }, ...row));
      this.matchEl.replaceChildren(...parts);
    }

    /** A skill goes on resumes only after the user says, in so many words, that they have it. */
    _confirmSkill(skill) {
      const clear = () => this.confirmEl.replaceChildren();
      this.confirmEl.replaceChildren(el('div', { class: 'note' },
        `Do you really have ${skill}? It will be added to your verified skills and can appear on ` +
        'your resumes.',
        el('div', { class: 'row' },
          el('button', { class: 'b primary', onclick: (e) => {
            e.target.disabled = true;
            this.actions.addSkill(skill);
          } }, 'Yes, I have it'),
          el('button', { class: 'b', onclick: clear }, 'No'))));
    }

    matchError(message) {
      if (this.confirmEl && this.confirmEl.isConnected) {
        this.confirmEl.replaceChildren(el('div', { class: 'err' }, message));
      } else {
        this.matchEl.replaceChildren(el('div', { class: 'err' }, message));
      }
    }

    // ---- questions answered in the panel --------------------------------------------------

    /** One question left for the user, with a control to answer it here when that can work. */
    _question(n) {
      const row = el('div', { class: 'q', 'data-q': n.name },
        el('div', { class: 'label', title: 'Show this field',
          onclick: () => this.actions.focus(n.name) },
        `${n.label || n.name}${n.required ? ' (required)' : ''}`),
        el('div', { class: 'why' }, n.reason));
      if (!n.editable) return row;
      const f = n.field;
      const name = `Answer: ${n.label || n.name}`;
      let input;
      if (f.options.length || f.kind === 'checkbox') {
        const options = f.options.length ? f.options : ['Yes'];
        input = el('select', { 'aria-label': name }, el('option', { value: '' }, 'Choose…'),
          ...options.map((o) => el('option', { value: o }, o)));
      } else {
        input = f.kind === 'textarea' ? el('textarea', { 'aria-label': name, rows: '3' })
          : el('input', { 'aria-label': name, type: ['number', 'date'].includes(f.kind) ? f.kind : 'text' });
        if (f.max_length) input.maxLength = f.max_length;
      }
      if (this.drafts.has(n.name)) input.value = this.drafts.get(n.name);
      input.addEventListener('input', () => this._count());
      this.editors.set(n.name, input);
      row.append(input);
      if (f.kind === 'textarea') {
        const hint = el('div', { class: 'why', 'aria-live': 'polite' });
        row.append(el('button', { class: 'link', onclick: async () => {
          hint.textContent = 'Looking through your resume…';
          const d = await this.actions.draft(n);
          hint.textContent = d.text ? 'From your verified resume. Edit it to answer the question.'
            : d.reason;
          if (d.text) { input.value = d.text; this._count(); }
        } }, 'Start from my resume'), hint);
      }
      return row;
    }

    _count() {
      if (!this.answerBtn) return;
      const n = [...this.editors.values()].filter((i) => i.value.trim()).length;
      this.answerBtn.disabled = n === 0;
      this.answerBtn.textContent = n > 1 ? `Fill and remember (${n})` : 'Fill and remember';
    }

    /** The user answered a question on the page itself: offer to remember that answer. */
    typed(name, value) {
      const input = this.editors.get(name);
      if (!input) return;
      input.value = value;
      this._count();
    }

    async _answerAll() {
      const items = [...this.editors].map(([name, i]) => ({ name, value: i.value.trim() }))
        .filter((x) => x.value);
      if (!items.length) return;
      this.answerBtn.disabled = true;
      this.answerNote.textContent = 'Filling…';
      const res = await this.actions.answer(items);
      for (const r of res.items) {
        const row = [...this.bodyEl.querySelectorAll('.q')].find((q) => q.dataset.q === r.name);
        if (!row || !r.ok) continue;
        this.editors.delete(r.name);
        this.drafts.delete(r.name);
        const label = row.querySelector('.label');
        row.replaceChildren(label, el('div', { class: 'done' }, r.message));
      }
      this.answerNote.textContent = res.error || '';
      const left = this.bodyEl.querySelectorAll('.q').length -
        this.bodyEl.querySelectorAll('.q .done').length;
      this.countEl.textContent = left ? `· ${left} need you` : '';
      this.needsTitle.textContent = left ? `Needs you (${left})` : 'All questions answered';
      this._count();
      if (!this.editors.size) this.answerBtn.remove();
    }

    result(r) {
      this._set();
      this.answerBtn = null;
      const filled = r.report.filter((x) => x.result === 'filled');
      const kept = r.report.filter((x) => x.result === 'kept');
      this.countEl.textContent = r.needs.length ? `· ${r.needs.length} need you` : '';
      const parts = [];
      const done = filled.length + kept.length + r.files.length;
      parts.push(el('div', { class: 'bar', role: 'img',
        'aria-label': `${done} of ${done + r.needs.length} answered` },
      el('i', { style: `width: ${Math.round((100 * done) / Math.max(1, done + r.needs.length))}%` })));
      parts.push(el('div', { class: 'status' },
        `Filled ${filled.length} field${filled.length === 1 ? '' : 's'}` +
        (r.files.length ? ` and attached ${r.files.length} document${r.files.length === 1 ? '' : 's'}` : '') +
        '. Review the page, then submit it yourself.'));
      if (r.needs.length) {
        this.needsTitle = el('h4', {}, `Needs you (${r.needs.length})`);
        parts.push(this.needsTitle, ...r.needs.map((n) => this._question(n)));
        if (r.needs.some((n) => n.editable)) {
          this.answerBtn = el('button', { class: 'b primary', disabled: '',
            onclick: () => this._answerAll() }, 'Fill and remember');
          this.answerNote = el('div', { class: 'why err', 'aria-live': 'polite' });
          parts.push(this.answerBtn, this.answerNote, el('div', { class: 'muted' },
            'Answer here or on the page. Remembered answers fill every later form.'));
        }
      }
      if (r.files.length) {
        parts.push(el('h4', {}, 'Documents'));
        parts.push(el('ul', {}, ...r.files.map((f) => el('li', {}, `${f.label}: ${f.filename}`,
          el('span', { class: `badge${f.status === 'approved' ? ' ok' : ''}` },
            f.status === 'approved' ? 'approved' : 'draft')))));
      }
      if (r.drafts && r.drafts.length) {
        parts.push(el('h4', {}, `Drafted answers: check before you submit (${r.drafts.length})`));
        parts.push(el('ul', {}, ...r.drafts.map((g) => el('li', {
          class: 'need draft', title: 'Show this field', onclick: () => this.actions.focus(g.name),
        }, `${lead(g.label)}${g.value.length > 90 ? `${g.value.slice(0, 90)}…` : g.value}`))));
        parts.push(el('div', { class: 'muted' },
          'Written from your verified resume only. Edit them in your own words where you like.'));
      }
      if (r.general && r.general.length) {
        parts.push(el('h4', {}, `General answers (${r.general.length})`));
        parts.push(el('ul', {}, ...r.general.map((g) => el('li', {
          class: 'need', title: 'Show this field', onclick: () => this.actions.focus(g.name),
        }, `${lead(g.label)}${g.value.length > 90 ? `${g.value.slice(0, 90)}…` : g.value}`))));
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
      this.bodyEl.replaceChildren(...parts);
      this._count();
    }

    info(message) {
      this._set(el('div', { class: 'status' }, message),
        el('div', { class: 'row' },
          el('button', { class: 'b', onclick: () => this.actions.dashboard() }, 'Dashboard')));
    }
  }

  root.JHPanel = Panel;
})(globalThis);
