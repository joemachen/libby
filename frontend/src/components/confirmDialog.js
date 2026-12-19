/**
 * confirmDialog — in-app replacement for window.confirm().
 *
 * Usage:
 *   if (await confirmDialog({ title: "Remove book?", message: "…", confirmLabel: "Remove", danger: true })) { … }
 *
 * Resolves true when confirmed; false on Cancel, Esc or a backdrop click.
 * Uses a native <dialog>, so it stacks correctly above other open modals.
 */

let _dialog = null;
let _resolve = null;

/**
 * @param {{ title: string, message?: string, confirmLabel?: string, cancelLabel?: string, danger?: boolean }} opts
 * @returns {Promise<boolean>}
 */
export function confirmDialog({ title, message = "", confirmLabel = "Confirm", cancelLabel = "Cancel", danger = false }) {
    if (!_dialog) {
        _dialog = _build();
        document.body.appendChild(_dialog);
    }
    // A second call while one is open cancels the first
    _settle(false);

    _dialog.querySelector(".confirm-title").textContent = title;
    const msg = _dialog.querySelector(".confirm-message");
    msg.textContent = message;
    msg.hidden = !message;
    _dialog.querySelector(".confirm-cancel").textContent = cancelLabel;
    const ok = _dialog.querySelector(".confirm-ok");
    ok.textContent = confirmLabel;
    ok.classList.toggle("btn-danger", danger);

    return new Promise(resolve => {
        _resolve = resolve;
        _dialog.showModal();
        // Destructive actions default to Cancel so Enter can't trigger them
        (danger ? _dialog.querySelector(".confirm-cancel") : ok).focus();
    });
}

function _settle(result) {
    const resolve = _resolve;
    _resolve = null;
    if (_dialog?.open) _dialog.close();
    resolve?.(result);
}

function _build() {
    const d = document.createElement("dialog");
    d.className = "confirm-modal";
    d.innerHTML = `
<div class="confirm-card" role="document">
  <h2 class="confirm-title"></h2>
  <p class="confirm-message"></p>
  <div class="confirm-actions">
    <button type="button" class="btn-ghost confirm-cancel"></button>
    <button type="button" class="btn-primary confirm-ok"></button>
  </div>
</div>`.trim();

    d.querySelector(".confirm-cancel").addEventListener("click", () => _settle(false));
    d.querySelector(".confirm-ok").addEventListener("click", () => _settle(true));
    d.addEventListener("click", e => { if (e.target === d) _settle(false); });
    // Esc closes natively; make sure the promise still resolves
    d.addEventListener("close", () => { if (!d.open) _settle(false); });
    return d;
}
