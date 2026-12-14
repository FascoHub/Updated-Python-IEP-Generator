/* Small DOM helpers. h('div', {class:'x', onclick: fn}, 'text', childNode, ...) builds elements safely (no innerHTML). */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'class') el.className = v;
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'selected' || k === 'open') el[k] = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  const add = (c) => { if (c === null || c === undefined || c === false) return; if (Array.isArray(c)) c.forEach(add); else el.append(c.nodeType ? c : document.createTextNode(String(c))); };
  kids.forEach(add);
  return el;
}
export const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };
export const $ = (sel, root = document) => root.querySelector(sel);
export const debounce = (fn, ms = 450) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

export function toast(message, kind = 'ok') {
  const t = h('div', { class: `toast ${kind}` }, message);
  $('#toasts').append(t);
  setTimeout(() => t.remove(), kind === 'danger' ? 6000 : 3200);
}
export const fmtDate = (iso) => { try { return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }); } catch { return iso; } };
export const initials = (name) => name.split(/\s+/).filter(Boolean).map((p) => p[0].toUpperCase() + '.').join('');

export const tag = (text, kind = 'neutral') => h('span', { class: `tag ${kind}` }, text);
export const callout = (text, kind = 'info', title) => h('div', { class: `callout ${kind}`, role: kind === 'danger' ? 'alert' : null }, title ? h('strong', null, title + ' ') : null, text);

export function field(label, control, { help, error, id } = {}) {
  const wrap = h('div', { class: 'field' + (error ? ' has-error' : '') });
  const lab = h('label', { for: id || control.id }, label);
  wrap.append(lab, control);
  if (help) wrap.append(h('div', { class: 'help' }, help));
  if (error) wrap.append(h('div', { class: 'error', role: 'alert' }, error));
  return wrap;
}

export function modal({ title, body, actions }) {
  const back = h('div', { class: 'modal-back', onclick: (e) => { if (e.target === back) close(); } });
  const close = () => back.remove();
  const box = h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    h('h2', null, title), body, h('div', { class: 'modal-actions' }, actions(close)));
  back.append(box); document.body.append(back);
  box.querySelector('button, input')?.focus();
  return close;
}
export const button = (text, onclick, kind = 'secondary', extra = {}) => h('button', { type: 'button', class: `btn ${kind}`, onclick, ...extra }, text);
