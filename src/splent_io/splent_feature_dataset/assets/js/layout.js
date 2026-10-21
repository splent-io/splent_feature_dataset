/* splent_feature_dataset, the script of every page that shows datasets.
 *
 * The layout.scripts hook (hooks/dataset_layout_scripts.html) adds it to
 * every page, after the QR dialog it opens. It does four things.
 *
 * - The QR dialog of the DOI pills (dataset/_qr_modal.html) opens on a
 *   click on any .dataset-qr-trigger, or through openDatasetQrModal().
 * - The copy button of the DOI pills copies the element its
 *   data-copy-target names. copyText() stays for pages that call it inline.
 * - The format menus of the dataset page, My datasets and the header
 *   ([data-download-menu]) download the ticked formats.
 * - The format menus of the home section keep their Download button
 *   disabled while no format is ticked.
 *
 * It needs no script of the shell that draws the page, and it uses
 * Bootstrap's tooltip only when the shell has Bootstrap. It is a plain
 * script, not a module, served as it is, so it is not in the webpack bundle.
 */

// Copies the text of the element with this id. The button is the one that
// asked, or the older inline copyText('<id>') button other pages still draw.
// It says "Copied!" for a moment, through its tooltip when the shell has
// Bootstrap and through its title otherwise.
function copyText(id, button) {
    const source = document.getElementById(id);
    if (!source || !navigator.clipboard) return;
    const trigger = button || document.querySelector(`[onclick="copyText('${id}')"]`);
    navigator.clipboard.writeText(source.innerText).then(() => {
        if (!trigger) return;
        const original = trigger.getAttribute('data-bs-original-title') || trigger.getAttribute('title') || '';
        const copied = trigger.dataset.copiedLabel || 'Copied!';
        const tooltip = window.bootstrap && bootstrap.Tooltip
            ? bootstrap.Tooltip.getInstance(trigger)
            : null;
        if (tooltip) {
            trigger.setAttribute('data-bs-original-title', copied);
            tooltip.show();
        } else {
            trigger.setAttribute('title', copied);
        }
        setTimeout(() => {
            if (tooltip) {
                trigger.setAttribute('data-bs-original-title', original);
                tooltip.hide();
            } else {
                trigger.setAttribute('title', original);
            }
        }, 1500);
    });
}

(function () {
    'use strict';

    // Runs fn once the page is parsed, now if it already is.
    function onReady(fn) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', fn);
        } else {
            fn();
        }
    }

    // ── QR dialog ───────────────────────────────────────────────────────

    if (!window.openDatasetQrModal) {
        // Opens the dialog for a dataset, and says whether it could.
        window.openDatasetQrModal = function (datasetId, doiUrl) {
            const dialog = document.getElementById('datasetQrModal');
            if (!dialog || typeof dialog.showModal !== 'function') return false;
            const base = `/datasets/${datasetId}/qr`;
            document.getElementById('datasetQrModalImage').src = `${base}?format=png&t=${Date.now()}`;
            const urlEl = document.getElementById('datasetQrModalUrl');
            urlEl.textContent = doiUrl || '';
            urlEl.href = doiUrl || '#';
            document.getElementById('datasetQrDownloadPng').href = `${base}?format=png&download=1`;
            document.getElementById('datasetQrDownloadSvg').href = `${base}?format=svg&download=1`;
            document.getElementById('datasetQrDownloadJpg').href = `${base}?format=jpg&download=1`;
            if (!dialog.open) dialog.showModal();
            return true;
        };
    }

    // ── Clicks: the QR triggers, the dialog's backdrop, the copy buttons ──

    document.addEventListener('click', (event) => {
        const target = event.target;
        if (!target || !target.closest) return;

        // Any .dataset-qr-trigger opens the dialog. One that is a link to
        // the PNG follows it when the dialog cannot open.
        const trigger = target.closest('.dataset-qr-trigger');
        if (trigger) {
            const id = parseInt(trigger.dataset.datasetId, 10);
            if (Number.isNaN(id)) return;
            if (window.openDatasetQrModal(id, trigger.dataset.doiUrl || '')) event.preventDefault();
            return;
        }

        // A click on the backdrop lands on the dialog itself, never on its
        // content, and closes it.
        const dialog = document.getElementById('datasetQrModal');
        if (dialog && dialog.open && target === dialog) {
            dialog.close();
            return;
        }

        const copyButton = target.closest('[data-copy-target]');
        if (copyButton) copyText(copyButton.dataset.copyTarget, copyButton);
    });

    // ── Format menus of the dataset page, My datasets and the header ──────

    function bindDownloadMenu(menu) {
        const downloadButton = menu.querySelector('[data-download-formats-action]');
        const baseUrl = downloadButton && downloadButton.dataset.downloadBaseUrl;
        const formatCheckboxes = Array.from(menu.querySelectorAll('.download-format-checkbox'));
        if (!downloadButton || !baseUrl || formatCheckboxes.length === 0) return;

        const updateButtonState = () => {
            downloadButton.disabled = !formatCheckboxes.some((checkbox) => checkbox.checked);
        };
        formatCheckboxes.forEach((checkbox) => checkbox.addEventListener('change', updateButtonState));

        downloadButton.addEventListener('click', () => {
            const selectedFormats = formatCheckboxes
                .filter((checkbox) => checkbox.checked)
                .map((checkbox) => checkbox.value);
            if (selectedFormats.length === 0) return;
            const downloadUrl = new URL(baseUrl, window.location.origin);
            selectedFormats.forEach((format) => downloadUrl.searchParams.append('formats', format));
            window.location.href = downloadUrl.toString();
        });

        updateButtonState();
    }

    // ── Format menus of the home section ─────────────────────────────────

    // Each is a plain form that works without this script. Without it the
    // Download button only looks idle (dataset.css), and the download route
    // answers a menu sent with no format ticked with a message.
    const HOME_MENU = '.datasets-home-download-menu';

    function syncHomeMenu(form) {
        const submit = form.querySelector('button[type="submit"]');
        if (!submit) return;
        const formats = Array.from(form.querySelectorAll('input[name="formats"]'));
        submit.disabled = !formats.some((checkbox) => checkbox.checked);
    }

    function syncHomeMenus() {
        document.querySelectorAll(HOME_MENU).forEach(syncHomeMenu);
    }

    document.addEventListener('change', (event) => {
        const form = event.target && event.target.closest ? event.target.closest(HOME_MENU) : null;
        if (form) syncHomeMenu(form);
    });
    // A page restored from the back and forward cache keeps the boxes the
    // reader left, so the buttons follow them again.
    window.addEventListener('pageshow', syncHomeMenus);

    onReady(() => {
        document.querySelectorAll('[data-download-menu]').forEach(bindDownloadMenu);
        syncHomeMenus();
    });
})();
