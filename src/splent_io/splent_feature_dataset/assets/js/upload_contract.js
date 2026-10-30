/* splent_feature_dataset, the upload contract of the upload form.
 *
 * dataset defines it and a feature stacked on top implements it (hubfile,
 * with its dropzone). The upload step of the form opens the
 * dataset.form.upload slot for the provider's zone, and the form's scripts
 * reach the provider only through this registry, so dataset never names the
 * feature that takes the files: hubfile requires dataset, never the reverse.
 *
 * The form loads this file before the dataset.form.scripts slot, so the
 * registry is there before any provider's script runs. It is a plain
 * script, not a module, served as it is, so it is not in the webpack bundle.
 *
 * A provider is an object with two methods, and a third the form sends:
 *
 *   files()      -> [{ name, status, message }], one per file it holds, in
 *                   order. status is text, one of STATUSES: 'queued' (not
 *                   sent yet), 'uploading', 'success' (staged on the server,
 *                   ready for the dataset), 'error' or 'canceled'. message
 *                   says what went wrong, for an 'error'.
 *   hasErrors()  -> true while a file is 'error' or 'canceled'.
 *   manifest()   -> { upload_id, parts }, the upload the files are staged
 *                   in and the ones the dataset takes, in order. The form
 *                   sends them as upload_id and upload_parts_file (a JSON
 *                   list of the parts), and the dataset takes those files
 *                   and nothing else.
 *
 * It calls SPLENT.dataset.uploads.register(provider) once it can answer,
 * which sends READY ('dataset:upload-ready') on the document, and
 * SPLENT.dataset.uploads.changed() whenever its files change, which sends
 * CHANGE ('dataset:upload-change'). Both carry { provider } as detail.
 *
 * The form asks with SPLENT.dataset.uploads.provider(), null while no
 * provider has registered, or waits with whenReady(callback), which calls
 * back at once when one already has.
 */
(function () {
    'use strict';

    const splent = (window.SPLENT = window.SPLENT || {});
    const dataset = (splent.dataset = splent.dataset || {});
    if (dataset.uploads) return;

    const STATUSES = Object.freeze(['queued', 'uploading', 'success', 'error', 'canceled']);
    const READY = 'dataset:upload-ready';
    const CHANGE = 'dataset:upload-change';
    let current = null;

    function send(type) {
        document.dispatchEvent(new CustomEvent(type, { detail: { provider: current } }));
    }

    dataset.uploads = Object.freeze({
        STATUSES,
        READY,
        CHANGE,

        register(provider) {
            if (!provider || typeof provider.files !== 'function' || typeof provider.hasErrors !== 'function') {
                throw new TypeError('An upload provider answers files() and hasErrors().');
            }
            current = provider;
            send(READY);
            send(CHANGE);
        },

        provider() {
            return current;
        },

        whenReady(callback) {
            if (current) {
                callback(current);
                return;
            }
            document.addEventListener(READY, (event) => callback(event.detail.provider), { once: true });
        },

        changed() {
            if (current) send(CHANGE);
        },
    });
})();
