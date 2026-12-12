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


# Runs in the page. Labels come from <label for>, an enclosing <label>, aria-label, or the
# radio group's <legend>, in that order. Hidden inputs are reported so CAPTCHA tokens and
# similar required hidden fields can be detected, but they are never filled.
EXTRACT_JS = r"""
(formSelector) => {
  const form = document.querySelector(formSelector) || document.querySelector('form');
  if (!form) return [];
  const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').replace(/\*/g, '').trim() : '');
  const labelFor = (el) => {
    if (el.id) {
      const l = form.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return text(l);
    }
    const wrap = el.closest('label');
    if (wrap && el.type !== 'radio' && el.type !== 'checkbox') return text(wrap);
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    return el.getAttribute('placeholder') || el.name;
  };
  const out = new Map();
  for (const el of form.querySelectorAll('input, select, textarea')) {
    if (!el.name || el.disabled) continue;
    const type = el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
      : (el.type || 'text').toLowerCase();
    if (['submit', 'button', 'reset', 'image'].includes(type)) continue;
    if (type === 'radio') {
      const prev = out.get(el.name);
      const legend = text(el.closest('fieldset')?.querySelector('legend'));
      const optLabel = text(el.closest('label')) || el.value;
      if (prev) { prev.options.push(optLabel); prev.required ||= el.required; continue; }
      out.set(el.name, { name: el.name, label: legend || el.name, kind: 'radio',
        required: el.required, options: [optLabel], accept: null });
      continue;
    }
    const options = type === 'select'
      ? [...el.options].filter((o) => o.value !== '').map((o) => o.textContent.trim()) : [];
    out.set(el.name, { name: el.name, label: labelFor(el), kind: type, required: el.required,
      options, accept: el.getAttribute('accept') });
  }
  return [...out.values()];
}
"""
