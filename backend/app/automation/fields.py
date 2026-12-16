"""Form field discovery: read every control of an application form with its visible label."""

from typing import Literal

from pydantic import BaseModel, Field

FieldKind = Literal["text", "email", "tel", "url", "number", "textarea", "select", "radio",
                    "checkbox", "file", "date", "hidden", "password"]


class FormField(BaseModel):
    name: str
    label: str
    kind: FieldKind
    required: bool = False
    options: list[str] = Field(default_factory=list)
    accept: str | None = None


# Runs in the page. Works on plain HTML forms and on single-page apps:
# * The container is the form selector's first match (a <form> or any element), else the
#   first <form>, else the whole page. Open shadow roots are searched too (SmartRecruiters).
# * A control is identified by its name; one without a name by "#" + its id, which the
#   adapters turn back into a locator. Controls with neither are skipped, and so are
#   controls on a step that is not showing (multi-step forms are read one step at a time).
# * Labels come from <label for>, an enclosing <label>, aria-labelledby, aria-label, the
#   group's <legend> or question heading, data-ui, placeholder, then the name.
# * Radios, and checkboxes that share one name, become one choice question with options.
# Hidden inputs are reported so CAPTCHA tokens and similar required hidden fields can be
# detected, but they are never filled.
EXTRACT_JS = r"""
(formSelector) => {
  const deepAll = (root, sel) => {
    const out = [...root.querySelectorAll(sel)];
    if (root.shadowRoot) out.push(...deepAll(root.shadowRoot, sel));
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) out.push(...deepAll(el.shadowRoot, sel));
    }
    return out;
  };
  const deepFirst = (sel) => document.querySelector(sel) || deepAll(document, sel)[0] || null;
  // Candidates in order of preference: the first one present wins.
  const pick = (list) => { for (const sel of (list || '').split(',')) {
    const hit = sel.trim() && deepFirst(sel.trim()); if (hit) return hit; } return null; };
  const form = pick(formSelector) || document.querySelector('form') || document.body;
  if (!form) return [];
  const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').replace(/[*✱]/g, '').trim()
    : '');
  // A control on a step of the form that is not showing (an ancestor is display:none).
  // The control itself may be hidden: sites often hide the real input behind a styled one.
  const offStep = (el) => {
    let p = el.parentElement || el.getRootNode()?.host;
    while (p) {
      if (getComputedStyle(p).display === 'none') return true;
      p = p.parentElement || p.getRootNode()?.host;
    }
    return false;
  };
  const rootOf = (el) => el.getRootNode ? el.getRootNode() : document;
  const byId = (el, id) => { const r = rootOf(el); return (r.getElementById ? r.getElementById(id)
    : null) || document.getElementById(id); };
  const labelled = (el) => {
    const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    return ids.map((id) => text(byId(el, id))).filter(Boolean).join(' ');
  };
  const labelFor = (el) => {
    if (el.id) {
      const l = rootOf(el).querySelector?.(`label[for="${CSS.escape(el.id)}"]`);
      if (l && text(l)) return text(l);
    }
    if (el.labels && el.labels[0] && text(el.labels[0]) && el.type !== 'radio'
        && el.type !== 'checkbox') return text(el.labels[0]);
    const wrap = el.closest('label');
    if (wrap && el.type !== 'radio' && el.type !== 'checkbox' && text(wrap)) return text(wrap);
    return labelled(el) || el.getAttribute('aria-label') || el.getAttribute('data-ui')
      || el.getAttribute('placeholder') || el.name || el.id;
  };
  // The question a group of radios or checkboxes answers: its legend, its radiogroup's label,
  // or the nearest label-like text that comes before the group inside a container holding
  // only this group's controls. Climbing stops at a container that holds another question's
  // controls, so a group can never take a neighbouring question's label (and answer); with
  // no label found, the name stands and the question goes to the user.
  const groupLabel = (el, optionTexts) => {
    const legend = text(el.closest('fieldset')?.querySelector('legend'));
    if (legend) return legend;
    const group = el.closest('[role=radiogroup], [role=group]');
    if (group) {
      const l = labelled(group) || group.getAttribute('aria-label');
      if (l) return l;
    }
    const foreign = (node) => [...node.querySelectorAll('input, select, textarea')].some(
      (c) => c.name !== el.name && c.type !== 'hidden');
    let node = el.parentElement;
    for (let depth = 0; node && node !== form.parentElement && depth < 6; depth++) {
      if (foreign(node)) break;
      let best = '';
      const cands = node.querySelectorAll('label, legend, [class*=label], [class*=question], '
        + '[class*=title], h3, h4, p, span, div');
      for (const c of cands) {
        if (c.contains(el) || c.querySelector('input, select, textarea')) continue;
        if (!(c.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
        const t = text(c);
        if (t && t.length > 2 && t.length < 400 && !optionTexts.includes(t)) best = t;
      }
      if (best) return best;
      node = node.parentElement;
    }
    return el.name;
  };
  const optionText = (el) => text(el.closest('label')) || (el.id && text(rootOf(el)
    .querySelector?.(`label[for="${CSS.escape(el.id)}"]`))) || el.value;
  const controls = deepAll(form, 'input, select, textarea');
  const groups = new Map();
  for (const el of controls) {
    if ((el.type === 'radio' || el.type === 'checkbox') && el.name) {
      groups.set(el.name, (groups.get(el.name) || 0) + 1);
    }
  }
  const out = new Map();
  for (const el of controls) {
    if (el.disabled || (el.type !== 'hidden' && offStep(el))) continue;
    const key = el.name || (el.id ? '#' + el.id : '');
    if (!key) continue;
    const type = el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
      : (el.type || 'text').toLowerCase();
    if (['submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'radio' || (type === 'checkbox' && (groups.get(el.name) || 0) > 1)) {
      const prev = out.get(key);
      const opt = optionText(el);
      if (prev) { prev.options.push(opt); prev.required ||= required; continue; }
      const names = controls.filter((c) => c.name === el.name).map(optionText);
      out.set(key, { name: key, label: groupLabel(el, names), kind: 'radio', required,
        options: [opt], accept: null });
      continue;
    }
    if (type === 'checkbox') {
      out.set(key, { name: key, label: text(el.closest('label')) || labelFor(el),
        kind: 'checkbox', required, options: [], accept: null });
      continue;
    }
    const options = type === 'select'
      ? [...el.options].filter((o) => o.value !== '').map((o) => o.textContent.trim()) : [];
    out.set(key, { name: key, label: labelFor(el), kind: type, required, options,
      accept: el.getAttribute('accept') });
  }
  return [...out.values()];
}
"""


def css_string(value: str) -> str:
    """Escape a value for use inside a double-quoted CSS attribute selector."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\a ")


def locator_for(key: str) -> str:
    """CSS for a field key from EXTRACT_JS: a name, or "#" + id for a control without one."""
    if key.startswith("#"):
        return f'[id="{css_string(key[1:])}"]'
    return f'[name="{css_string(key)}"]'
