/**
 * DetailModal — everything Libby knows about one book, plus its actions.
 * Opened by clicking (or pressing Enter on) a book card.
 *
 * Usage:
 *   DetailModal.init({ onSend, onEdit, onSetStatus })
 *   DetailModal.open(book, { onDevice, deviceConnected })
 *   DetailModal.update(book)        — refresh if this book is the one shown
 */

import { esc, titleHue } from "./bookCard.js";

const STATUSES = [
    { value: "unread",  label: "Unread" },
    { value: "reading", label: "Reading" },
    { value: "read",    label: "Read" },
];

let _dialog = null;
let _book = null;
let _ctx = { onDevice: false, deviceConnected: false };
let _callbacks = {};

export const DetailModal = {
    /** @param {{ onSend?: Function, onEdit?: Function, onSetStatus?: Function }} callbacks */
    init(callbacks = {}) {
        _callbacks = callbacks;
    },

    /**
     * @param {object} book
     * @param {{ onDevice?: boolean, deviceConnected?: boolean }} [ctx]
     */
    open(book, ctx = {}) {
        if (!_dialog) {
            _dialog = _build();
            document.body.appendChild(_dialog);
        }
        _book = book;
        _ctx = { onDevice: false, deviceConnected: false, ...ctx };
        _render();
        if (!_dialog.open) _dialog.showModal();
    },

    /** Re-render with fresh data if `book` is the one currently shown. */
    update(book, ctx) {
        if (!_dialog?.open || !_book || book.id !== _book.id) return;
        _book = book;
        if (ctx) _ctx = { ..._ctx, ...ctx };
        _render();
    },

    /** Update device state (connected / this book on device) while open. */
    setContext(ctx) {
        if (!_dialog?.open) return;
        _ctx = { ..._ctx, ...ctx };
        _render();
    },

    /** @returns {string|null} id of the book being shown, if open */
    currentId() {
        return _dialog?.open ? _book?.id ?? null : null;
    },

    close() {
        _dialog?.close();
    },
};

// ---------------------------------------------------------------------------
// Build / render
// ---------------------------------------------------------------------------

function _build() {
    const d = document.createElement("dialog");
    d.className = "detail-modal";
    d.setAttribute("aria-labelledby", "detail-title");

    d.addEventListener("click", e => {
        if (e.target === d) { DetailModal.close(); return; }
        const btn = e.target.closest("[data-detail-action]");
        if (!btn || !_book) return;
        const action = btn.dataset.detailAction;
        if (action === "close")  DetailModal.close();
        if (action === "send")   _callbacks.onSend?.(_book.id, _book.title);
        if (action === "edit")   _callbacks.onEdit?.(_book.id);
        if (action === "status") _callbacks.onSetStatus?.(_book.id, btn.dataset.status);
    });
    return d;
}

function _render() {
    const b = _book;
    const cover = b.cover_path
        ? `<img src="${esc(b.cover_path)}" alt="" />`
        : `<div class="cover-placeholder" style="--hue:${titleHue(b.title)}">
             <span class="cover-initial">${esc((b.title || "?")[0].toUpperCase())}</span>
           </div>`;

    const status = b.read_status || "unread";
    const statusButtons = STATUSES.map(s => `
<button type="button" class="detail-status-btn status-${s.value}"
        data-detail-action="status" data-status="${s.value}"
        aria-pressed="${s.value === status}">${s.label}</button>`).join("");

    const filename = (b.file_path || "").split(/[\\/]/).pop();
    const facts = [
        ["Publisher", b.publisher],
        ["Language",  _language(b.language)],
        ["Added",     _date(b.date_added)],
        ["Size",      b.file_size != null ? _fmtBytes(b.file_size) : null],
        ["File",      filename, b.file_path],
    ].filter(([, value]) => value)
     .map(([label, value, tip]) =>
        `<dt>${label}</dt><dd ${tip ? `title="${esc(tip)}"` : ""}>${esc(value)}</dd>`
     ).join("");

    const sendLabel = !_ctx.deviceConnected ? "No device connected"
                    : _ctx.onDevice         ? "Send again"
                    :                         "Send to device";

    const paragraphs = _descriptionParagraphs(b.description);
    const description = paragraphs.length
        ? paragraphs.map(p => `<p>${esc(p)}</p>`).join("")
        : `<p class="detail-no-description">No description in this book's metadata.</p>`;

    _dialog.innerHTML = `
<div class="detail-card">
  <button type="button" class="btn-icon detail-close" data-detail-action="close" aria-label="Close">✕</button>
  <div class="detail-top">
    <div class="detail-cover">${cover}</div>
    <div class="detail-head">
      <h2 class="detail-title" id="detail-title">${esc(b.title)}</h2>
      ${b.author ? `<p class="detail-author">${esc(b.author)}</p>` : ""}
      <div class="detail-status" role="group" aria-label="Read status">${statusButtons}</div>
      <dl class="detail-facts">${facts}</dl>
      ${_ctx.onDevice ? `<p class="detail-on-device">On device</p>` : ""}
      <div class="detail-actions">
        <button type="button" class="btn-primary" data-detail-action="send"
                ${_ctx.deviceConnected ? "" : "disabled"}>${sendLabel}</button>
        <button type="button" class="btn-ghost" data-detail-action="edit">Edit</button>
      </div>
    </div>
  </div>
  <div class="detail-description">${description}</div>
</div>`.trim();
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * EPUB descriptions are often HTML. Turn one into plain-text paragraphs;
 * nothing from the book is ever inserted as markup.
 * @param {string|null} raw
 * @returns {string[]}
 */
function _descriptionParagraphs(raw) {
    if (!raw) return [];
    const withBreaks = raw.replace(/<\/(p|div|h[1-6]|li|blockquote)\s*>|<br\s*\/?>/gi, "$&\n");
    const text = new DOMParser().parseFromString(withBreaks, "text/html").body.textContent || "";
    return text.split(/\n+/).map(s => s.replace(/\s+/g, " ").trim())
        .filter(s => /[\p{L}\p{N}]/u.test(s));   // drop empty and decoration-only lines ("**", "---")
}

function _language(code) {
    if (!code) return null;
    try {
        return new Intl.DisplayNames(undefined, { type: "language" }).of(code) || code;
    } catch {
        return code;
    }
}

function _date(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function _fmtBytes(n) {
    for (const u of ["B", "KB", "MB", "GB"]) {
        if (n < 1024) return `${u === "B" ? n : n.toFixed(1)} ${u}`;
        n /= 1024;
    }
    return `${n.toFixed(1)} TB`;
}
