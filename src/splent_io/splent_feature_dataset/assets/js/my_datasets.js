// My datasets (dataset/list_datasets.html): the dialog that publishes a
// draft and the one that sends the changes of a published dataset to its
// provider again. A failure is said inside the dialog, where it stays until
// it is closed (UXA-50); a success comes back to the list with ?done=<id>,
// whose banner says how it went from the dataset's own state. What they say,
// in the page's language, and the CSRF token their posts carry come from the
// page, as JSON in #dataset-list-config. Deleting a draft is a form with
// data-confirm (the framework's splent-ui.js). Bootstrap is the shell's (a
// peerDependency, window.bootstrap).
import { Modal } from 'bootstrap';

document.addEventListener('DOMContentLoaded', () => {
    const config = JSON.parse(document.getElementById('dataset-list-config').textContent);
    const { csrfToken, words, retryWords } = config;

    // The banner of the last publication, read first.
    document.getElementById('datasetDone')?.focus();

    // An account that has to confirm its address before it publishes is
    // sent where it does (auth's answer carries the place).
    function confirmAddressFirst(data) {
        if (!data.confirm_url) return false;
        window.location.href = data.confirm_url;
        return true;
    }

    // Back to the list, which says how it went.
    function backToList(datasetId, what) {
        const url = new URL(config.listUrl, window.location.href);
        url.searchParams.set('done', datasetId);
        if (what) url.searchParams.set('what', what);
        window.location.assign(url.toString());
    }

    // fields, when given, go as a form: the publish step's confirmation.
    async function post(url, fields) {
        const init = { method: 'POST', headers: { 'X-CSRFToken': csrfToken, Accept: 'application/json' } };
        if (fields) {
            init.body = new FormData();
            Object.entries(fields).forEach(([name, value]) => init.body.append(name, value));
        }
        const response = await fetch(url, init);
        try {
            return await response.json();
        } catch (error) {
            return {};
        }
    }

    // A failure in the dialog, as text: it can carry a server's answer.
    function sayError(box, message) {
        box.textContent = message;
        box.classList.remove('d-none');
        box.focus?.();
    }

    function clearError(box) {
        box.textContent = '';
        box.classList.add('d-none');
    }

    function setBusy(button, label) {
        button.disabled = true;
        const text = button.querySelector('.btn-text');
        button.dataset.idle = text.textContent;
        text.textContent = label;
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm ms-2';
        spinner.setAttribute('aria-hidden', 'true');
        button.append(spinner);
    }

    function setIdle(button) {
        button.disabled = false;
        button.querySelector('.btn-text').textContent = button.dataset.idle || '';
        button.querySelector('.spinner-border')?.remove();
    }

    const fill = (text, values) => Object.entries(values)
        .reduce((out, [key, value]) => out.replace(`%(${key})s`, value), text);

    // ── Publish a draft ──
    const syncModal = document.getElementById('syncConfirmModal');
    if (syncModal) {
        const syncBtn = document.getElementById('confirmSyncBtn');
        const heading = document.getElementById('syncConfirmLabel');
        const summary = document.getElementById('syncSummary');
        const declaration = document.getElementById('syncDeclaration');
        const declared = document.getElementById('syncAuthorsDeclared');
        const error = document.getElementById('syncError');
        let current = null;

        document.addEventListener('click', (event) => {
            const button = event.target.closest('.btn-sync');
            if (!button) return;
            event.preventDefault();
            current = button;
            heading.textContent = fill(words.heading, { title: `«${button.dataset.datasetTitle}»` });
            // The draft's summary, which the page wrote in a <template>.
            const template = document.getElementById(`publish-summary-${button.dataset.datasetId}`);
            summary.replaceChildren(template ? template.content.cloneNode(true) : '');
            syncBtn.querySelector('.btn-text').textContent = button.dataset.version
                ? fill(words.versionButton, { n: button.dataset.version })
                : words.button;
            declared.checked = false;
            declaration.classList.toggle('d-none', button.dataset.needsDeclaration !== '1');
            clearError(error);
            Modal.getOrCreateInstance(syncModal).show();
        });

        syncBtn.addEventListener('click', async () => {
            if (!current) return;
            const needsDeclaration = current.dataset.needsDeclaration === '1';
            if (needsDeclaration && !declared.checked) {
                sayError(error, words.declare);
                declared.focus();
                return;
            }
            clearError(error);
            setBusy(syncBtn, words.busy);
            try {
                // Pressing the dialog's button is what confirms it (DS-4).
                const fields = { confirm: '1' };
                if (needsDeclaration) fields.authors_declared = '1';
                const provider = document.getElementById('syncProvider');
                if (provider) fields.provider = provider.value;
                const data = await post(current.dataset.syncUrl, fields);
                if (confirmAddressFirst(data)) return;
                // Published (a DOI, or the hub's own identifier), still under
                // way when the page stopped waiting, or sent for review by
                // the hub's policy (202): the list says which.
                if (data.doi || data.pid || data.status === 'publishing' || data.status === 'submitted') {
                    backToList(current.dataset.datasetId);
                    return;
                }
                sayError(error, data.error || data.message || words.failed);
            } catch (failure) {
                sayError(error, words.offline);
            } finally {
                setIdle(syncBtn);
            }
        });
    }

    // ── Send the changes of a published dataset again ──
    const retryModal = document.getElementById('retrySyncConfirmModal');
    if (retryModal) {
        const retryBtn = document.getElementById('confirmRetrySyncBtn');
        const error = document.getElementById('retrySyncError');
        const alertEl = document.getElementById('retrySyncStatusAlert');
        const alertTitle = document.getElementById('retrySyncAlertTitle');
        const alertBody = document.getElementById('retrySyncAlertBody');
        const say = (key, provider) => fill(retryWords[key], { provider: provider || '' });
        let current = null;

        function setStatus(state, provider) {
            const tones = { checking: 'secondary', available: 'success', unavailable: 'warning' };
            alertEl.className = `alert alert-${tones[state]} d-flex align-items-center gap-2 mb-3`;
            alertTitle.textContent = say(state, provider);
            alertBody.textContent = state === 'checking' ? '' : say(`${state}Body`, provider);
        }

        // The dialog in the words of the dataset's provider, and its check,
        // where the provider says it is (its health_url): any failure, a 404
        // included, reads as the provider not answering.
        document.addEventListener('click', (event) => {
            const button = event.target.closest('.btn-retry-sync');
            if (!button) return;
            event.preventDefault();
            current = button;
            const provider = button.dataset.provider;
            document.getElementById('retrySyncConfirmLabel').textContent = say('retryTitle', provider);
            clearError(error);
            setStatus('checking', provider);
            Modal.getOrCreateInstance(retryModal).show();
            if (!button.dataset.healthUrl) {
                setStatus('unavailable', provider);
                return;
            }
            fetch(button.dataset.healthUrl)
                .then((response) => response.json())
                .then((data) => setStatus(data.success === true ? 'available' : 'unavailable', provider))
                .catch(() => setStatus('unavailable', provider));
        });

        retryBtn.addEventListener('click', async () => {
            if (!current) return;
            clearError(error);
            setBusy(retryBtn, retryWords.busy);
            try {
                const data = await post(current.dataset.retryUrl);
                if (confirmAddressFirst(data)) return;
                if (data.message && !data.error) {
                    backToList(current.dataset.datasetId, 'changes');
                    return;
                }
                sayError(error, data.error || retryWords.failed);
            } catch (failure) {
                sayError(error, words.offline);
            } finally {
                setIdle(retryBtn);
            }
        });
    }
});
