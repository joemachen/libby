/**
 * bookGrid — renders the cover grid and handles all card-level interactions
 * via event delegation (one listener for the whole grid).
 *
 * Selection mode: toggled by toggleSelectionMode(). While active, clicking a
 * card toggles its selection instead of triggering send/edit actions. A fixed
 * bulk-action bar appears at the bottom of the viewport.
 */

import { renderBookCard, titleHue, esc } from "./bookCard.js";

export const BookGrid = {
    el: null,
    _bulkBar: null,
    callbacks: {},

    // Selection state
    _selectionMode: false,
    _selected: new Set(),   // Set of book ids
    _anchorId: null,        // last card toggled — start of a shift-click range

    /**
     * Mount the component.
     * @param {HTMLElement} container
     * @param {{ onOpen?: Function, onSend?: Function, onEdit?: Function, onCycleStatus?: Function, onBulkSend?: Function, onBulkStrip?: Function, onSelectToggle?: Function }} callbacks
     */
    init(container, callbacks = {}) {
        this.el = container;
        this.callbacks = callbacks;
        this._bulkBar = this._createBulkBar();
        this._bindEvents();
    },

    /**
     * Re-render the grid from the current app state.
     * @param {{ books: object[], loading: boolean, search: string, author: string|null, statusFilter: string|null }} state
     * @param {Set<string>} [koboFilenames]  – filenames currently on the Kobo device
     */
    render(state, koboFilenames = new Set()) {
        const { books, loading, search, author, statusFilter } = state;

        if (loading) {
            this.el.innerHTML = this._skeletons(10);
            this._updateBulkBar();
            return;
        }

        if (!books.length) {
            const hasFilter = (search && search.trim()) || author || statusFilter;
            this.el.innerHTML = hasFilter
                ? this._noResultsHTML()
                : this._emptyLibraryHTML();
            this._updateBulkBar();
            return;
        }

        this.el.innerHTML = books.map(book => {
            const filename = (book.file_path || "").split(/[\\/]/).pop();
            return renderBookCard(book, {
                onDevice: koboFilenames.has(filename),
                selected:  this._selected.has(book.id),
            });
        }).join("\n");

        this._updateBulkBar();
    },

    // ── Selection API ─────────────────────────────────────────────────────────

    /** Toggle selection mode on/off. Clears selection when turning off. */
    toggleSelectionMode() {
        this._selectionMode = !this._selectionMode;
        if (!this._selectionMode) this._selected.clear();
        this._anchorId = null;
        this.el.classList.toggle("selection-mode", this._selectionMode);
        this._updateBulkBar();
        return this._selectionMode;
    },

    /** @returns {string[]} IDs of currently selected books. */
    getSelectedIds() {
        return [...this._selected];
    },

    /** Clear selection without leaving selection mode. */
    clearSelection() {
        this._selected.clear();
        this._anchorId = null;
        this.el.querySelectorAll(".book-card[data-selected]").forEach(card => {
            card.removeAttribute("data-selected");
            const cb = card.querySelector(".card-checkbox");
            if (cb) cb.checked = false;
        });
        this._updateBulkBar();
    },

    // ── Private ──────────────────────────────────────────────────────────────

    _bindEvents() {
        this.el.addEventListener("click", e => {
            // Checkbox click — always handle regardless of mode
            const cb = e.target.closest(".card-checkbox");
            if (cb) {
                e.stopPropagation();
                this._toggleSelect(cb.dataset.id, cb.checked);
                return;
            }

            // In selection mode, clicking anywhere on the card toggles selection;
            // shift-click selects the whole range from the last card toggled.
            if (this._selectionMode) {
                const card = e.target.closest(".book-card");
                if (!card) return;
                e.stopPropagation();
                if (e.shiftKey && this._anchorId) {
                    this._selectRange(this._anchorId, card.dataset.id);
                } else {
                    this._toggleSelect(card.dataset.id, !this._selected.has(card.dataset.id));
                }
                return;
            }

            // Normal mode — action buttons…
            const btn = e.target.closest("[data-action]");
            if (btn) {
                e.stopPropagation();
                const { action, id } = btn.dataset;
                const title = btn.closest(".book-card")
                    ?.querySelector(".book-title")?.textContent ?? "";
                if (action === "send")         this.callbacks.onSend?.(id, title);
                if (action === "edit")         this.callbacks.onEdit?.(id, title);
                if (action === "cycle-status") this.callbacks.onCycleStatus?.(id, btn.dataset.status);
                return;
            }

            // …otherwise a click on the card opens its detail view
            const card = e.target.closest(".book-card:not(.book-card-skeleton)");
            if (card) this.callbacks.onOpen?.(card.dataset.id);
        });

        // Keyboard: Enter / Space on a focused card acts like a click on it
        this.el.addEventListener("keydown", e => {
            if (e.key !== "Enter" && e.key !== " ") return;
            if (!e.target.classList?.contains("book-card")) return;   // not a button inside it
            e.preventDefault();
            const id = e.target.dataset.id;
            if (this._selectionMode) {
                this._toggleSelect(id, !this._selected.has(id));
            } else {
                this.callbacks.onOpen?.(id);
            }
        });

        // Broken cover images — replace with placeholder without re-rendering
        document.addEventListener("error", e => {
            const img = e.target;
            if (img.tagName !== "IMG" || !img.closest(".book-cover")) return;
            const coverEl = img.closest(".book-cover");
            const title = img.closest(".book-card")
                ?.querySelector(".book-title")?.textContent ?? "?";
            const hue = titleHue(title);
            const initial = esc((title || "?")[0].toUpperCase());
            img.replaceWith(
                Object.assign(document.createElement("div"), {
                    className: "cover-placeholder",
                    innerHTML: `<span class="cover-initial">${initial}</span>`,
                    style:     `--hue:${hue}`,
                })
            );
        }, true);
    },

    _toggleSelect(id, nowSelected) {
        if (nowSelected) {
            this._selected.add(id);
        } else {
            this._selected.delete(id);
        }
        this._anchorId = id;
        // Update card attribute + checkbox to match
        const card = this.el.querySelector(`.book-card[data-id="${id}"]`);
        if (card) {
            card.toggleAttribute("data-selected", nowSelected);
            const cb = card.querySelector(".card-checkbox");
            if (cb) cb.checked = nowSelected;
        }
        this._updateBulkBar();
    },

    /** Select every card between two ids (inclusive), in grid order. */
    _selectRange(fromId, toId) {
        const ids = [...this.el.querySelectorAll(".book-card[data-id]")].map(c => c.dataset.id);
        let a = ids.indexOf(fromId), b = ids.indexOf(toId);
        if (a === -1 || b === -1) { this._toggleSelect(toId, true); return; }
        if (a > b) [a, b] = [b, a];
        ids.slice(a, b + 1).forEach(id => this._toggleSelect(id, true));
        this._anchorId = toId;
    },

    /** Select every card on the page, or clear the selection if all are selected. */
    _toggleSelectAll() {
        const ids = [...this.el.querySelectorAll(".book-card[data-id]")].map(c => c.dataset.id);
        const allSelected = ids.length > 0 && ids.every(id => this._selected.has(id));
        ids.forEach(id => this._toggleSelect(id, !allSelected));
        this._anchorId = null;
    },

    _createBulkBar() {
        const bar = document.createElement("div");
        bar.className = "bulk-action-bar";
        bar.setAttribute("aria-live", "polite");
        bar.innerHTML = `
<div class="bulk-left">
  <span class="bulk-count"></span>
  <button class="btn-ghost bulk-all-btn" type="button">Select all</button>
</div>
<div class="bulk-actions">
  <button class="btn-ghost bulk-strip-btn" disabled>🧹 Remove OceanofPDF watermark</button>
  <button class="btn-primary bulk-send-btn" disabled>📤 Send to device</button>
  <button class="btn-ghost bulk-cancel-btn">Cancel</button>
</div>`;

        bar.querySelector(".bulk-send-btn").addEventListener("click", () => {
            const ids = this.getSelectedIds();
            if (ids.length) this.callbacks.onBulkSend?.(ids);
        });

        bar.querySelector(".bulk-strip-btn").addEventListener("click", () => {
            const ids = this.getSelectedIds();
            if (ids.length) this.callbacks.onBulkStrip?.(ids);
        });

        bar.querySelector(".bulk-all-btn").addEventListener("click", () => this._toggleSelectAll());

        bar.querySelector(".bulk-cancel-btn").addEventListener("click", () => {
            if (this._selectionMode) this.toggleSelectionMode();
            this.callbacks.onSelectToggle?.();
        });

        document.body.appendChild(bar);
        return bar;
    },

    /** Sync the bulk-action bar with current selection state. */
    _updateBulkBar() {
        if (!this._bulkBar) return;
        const count = this._selected.size;
        const visible = this._selectionMode;
        this._bulkBar.classList.toggle("bulk-bar-visible", visible);
        this._bulkBar.querySelector(".bulk-count").textContent =
            count === 0 ? "No books selected"
            : count === 1 ? "1 book selected"
            : `${count} books selected`;
        const onPage = this.el.querySelectorAll(".book-card[data-id]").length;
        const allBtn = this._bulkBar.querySelector(".bulk-all-btn");
        allBtn.hidden = onPage === 0;
        allBtn.textContent = onPage > 0 && count >= onPage ? "Select none" : "Select all";
        const sendBtn = this._bulkBar.querySelector(".bulk-send-btn");
        sendBtn.disabled = count === 0;
        const stripBtn = this._bulkBar.querySelector(".bulk-strip-btn");
        if (stripBtn) stripBtn.disabled = count === 0;
        // Send button stays disabled when no device — device.css handles the
        // pointer-events; here we also disable it for the non-connected state
        // via the app-level device-connected class.
        sendBtn.classList.toggle(
            "kobo-send-inactive",
            !document.getElementById("app")?.classList.contains("device-connected")
        );
    },

    _skeletons(n) {
        return Array.from({ length: n }, () => `
<div class="book-card book-card-skeleton">
  <div class="book-cover"></div>
  <div class="book-meta">
    <div class="skeleton-line"></div>
    <div class="skeleton-line skeleton-line-short"></div>
  </div>
</div>`).join("\n");
    },

    _emptyLibraryHTML() {
        return `
<div class="empty-state">
  <div class="empty-icon">📚</div>
  <h2>Your library is empty</h2>
  <p>Open <strong>Settings</strong> (the gear icon) to choose the folder that holds
     your EPUBs, then click <strong>Scan Library</strong> to import them.</p>
</div>`;
    },

    _noResultsHTML() {
        return `
<div class="empty-state">
  <div class="empty-icon">🔍</div>
  <h2>No results</h2>
  <p>No books match your current search or filter. Try different terms or clear the filter in the sidebar.</p>
</div>`;
    },
};
