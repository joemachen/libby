/**
 * EditModal — native <dialog>-based metadata editor.
 * Usage: EditModal.open(bookId, title, author, coverPath)
 *        EditModal.close()
 * Dispatches "book-updated" on document with detail: updatedBook on save.
 */

import { editBook, stripWatermark } from "../api.js";
import { confirmDialog } from "./confirmDialog.js";

let _dialog = null;
let _currentId = null;
let _original = { title: "", author: "" };   // values when the modal opened

export const EditModal = {
    /**
     * @param {string} bookId
     * @param {string} currentTitle
     * @param {string} currentAuthor
     * @param {string|null} currentCoverPath
     */
    open(bookId, currentTitle, currentAuthor, currentCoverPath = null) {
        _currentId = bookId;
        if (!_dialog) {
            _dialog = _buildDialog();
            document.body.appendChild(_dialog);
        }
        _populate(_dialog, currentTitle, currentAuthor, currentCoverPath);
        _dialog.showModal();
    },

    close() {
        _dialog?.close();
    },
};

// ---------------------------------------------------------------------------
// Build
// ---------------------------------------------------------------------------

function _buildDialog() {
    const d = document.createElement("dialog");
    d.className = "edit-modal";
    d.innerHTML = `
<div class="edit-modal-card">
  <h2 class="edit-modal-heading">Edit Metadata</h2>
  <div class="edit-modal-cover-row">
    <div class="edit-cover-preview" id="edit-cover-preview"></div>
    <label class="edit-cover-label">
      Change Cover
      <input type="file" id="edit-cover-input" accept="image/*" class="edit-file-input" />
    </label>
  </div>
  <div class="edit-fields">
    <label class="edit-field-label">
      Title
      <input type="text" id="edit-title" class="edit-text-input" />
    </label>
    <label class="edit-field-label">
      Author
      <input type="text" id="edit-author" class="edit-text-input" />
    </label>
  </div>
  <div class="edit-tools">
    <button class="btn-ghost edit-strip-btn" id="edit-strip" type="button"
            title="Remove OceanofPDF advertisement blocks injected into the book">
      🧹 Remove OceanofPDF watermark
    </button>
    <span class="edit-strip-status" id="edit-strip-status" aria-live="polite"></span>
  </div>
  <p class="edit-error" id="edit-error" hidden></p>
  <div class="edit-actions">
    <button class="btn-ghost" id="edit-cancel">Cancel</button>
    <button class="btn-primary" id="edit-save">Save</button>
  </div>
</div>`.trim();

    // Backdrop click closes
    d.addEventListener("click", e => { if (e.target === d) EditModal.close(); });

    d.querySelector("#edit-cancel").addEventListener("click", () => EditModal.close());

    d.querySelector("#edit-cover-input").addEventListener("change", e => {
        const file = e.target.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = ev => _setPreview(d, ev.target.result);
        reader.readAsDataURL(file);
    });

    d.querySelector("#edit-save").addEventListener("click", () => _save(d));

    d.querySelector("#edit-strip").addEventListener("click", () => _strip(d));

    return d;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function _populate(d, title, author, coverPath) {
    _original = { title: title || "", author: author || "" };
    d.querySelector("#edit-title").value = _original.title;
    d.querySelector("#edit-author").value = _original.author;
    d.querySelector("#edit-cover-input").value = "";
    _setPreview(d, coverPath);
    const err = d.querySelector("#edit-error");
    err.hidden = true;
    err.textContent = "";
    d.querySelector("#edit-strip-status").textContent = "";
}

async function _strip(d) {
    const btn    = d.querySelector("#edit-strip");
    const status = d.querySelector("#edit-strip-status");
    const errEl  = d.querySelector("#edit-error");

    const ok = await confirmDialog({
        title: "Remove OceanofPDF watermark blocks?",
        message: "The EPUB file is rewritten. The original is kept next to it as a .bak file.",
        confirmLabel: "Remove watermark",
    });
    if (!ok) return;

    btn.disabled = true;
    errEl.hidden = true;
    status.textContent = "Cleaning…";

    try {
        const { removed } = await stripWatermark(_currentId);
        status.textContent = removed > 0
            ? `Removed ${removed} block${removed !== 1 ? "s" : ""}.`
            : "No watermark blocks found.";
    } catch (err) {
        status.textContent = "";
        errEl.textContent = err.message;
        errEl.hidden = false;
    } finally {
        btn.disabled = false;
    }
}

function _setPreview(d, src) {
    const el = d.querySelector("#edit-cover-preview");
    if (src) {
        el.innerHTML = `<img src="${src}" alt="Cover preview" />`;
    } else {
        el.innerHTML = `<span class="edit-cover-placeholder">No cover</span>`;
    }
}

async function _save(d) {
    const saveBtn = d.querySelector("#edit-save");
    const errEl   = d.querySelector("#edit-error");

    errEl.hidden = true;

    const fd     = new FormData();
    const title  = d.querySelector("#edit-title").value.trim();
    const author = d.querySelector("#edit-author").value.trim();
    const file   = d.querySelector("#edit-cover-input").files[0];

    if (!title) {
        errEl.textContent = "Title cannot be empty.";
        errEl.hidden = false;
        return;
    }

    // Send only what changed, so an untouched Save never rewrites the EPUB.
    // An empty author is sent deliberately: it clears the author.
    if (title  !== _original.title)  fd.append("title",  title);
    if (author !== _original.author) fd.append("author", author);
    if (file)                        fd.append("cover",  file);

    if ([...fd.keys()].length === 0) {
        EditModal.close();
        return;
    }

    saveBtn.disabled = true;

    try {
        const updated = await editBook(_currentId, fd);
        document.dispatchEvent(new CustomEvent("book-updated", { detail: updated }));
        EditModal.close();
    } catch (err) {
        errEl.textContent = err.message;
        errEl.hidden = false;
    } finally {
        saveBtn.disabled = false;
    }
}
