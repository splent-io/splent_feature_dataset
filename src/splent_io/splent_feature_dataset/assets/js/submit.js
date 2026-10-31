import { authorCards, authorValues, declarationGiven, findDuplicateAuthor } from './authors.js';
import { formConfig } from './config.js';
import { descriptionText } from './editor.js';
import { hideError, showError } from './errors.js';
import { forgetForm } from './form_memory.js';

// The upload provider (hubfile's zone), through the contract.
function uploadProvider() {
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    return registry ? registry.provider() : null;
}

// The form's fields as the upload and the edit routes read them. The files
// are not among them: the upload provider has staged them on the server,
// and the form names the ones the dataset takes, its manifest. The edit of
// a draft sends one too, with the files its zone adds (DL-4).
function buildFormData() {
    const formData = new FormData();

    const provider = uploadProvider();
    if (provider && typeof provider.manifest === 'function') {
        const manifest = provider.manifest();
        if (manifest.upload_id && (manifest.parts || []).length) {
            formData.append("upload_id", manifest.upload_id);
            // One JSON file of them, whatever their number: as a field each,
            // thousands of files went past the server's form limits (RU-02).
            formData.append(
                "upload_parts_file",
                new Blob([JSON.stringify(manifest.parts)], { type: 'application/json' }),
                'upload_parts.json',
            );
        }
    }

    // Dataset type
    const datasetType = document.querySelector('input[name="dataset_type"]:checked')?.value || 'draft';
    formData.append("dataset_type", datasetType);

    // Dataset fields
    formData.append("title", document.querySelector('input[name="title"]')?.value || '');
    // Markdown, which the server renders and cleans (D21).
    formData.append("description", descriptionText());
    formData.append("publication_type", document.querySelector('select[name="publication_type"]')?.value || '');
    formData.append("publication_doi", document.querySelector('input[name="publication_doi"]')?.value || '');

    // Tags, Tagify's JSON, or a plain comma separated list without it
    const tagsRaw = document.querySelector("#tags")?.value || '';
    try {
        JSON.parse(tagsRaw).forEach(tag => formData.append("tags[]", tag.value));
    } catch (e) {
        tagsRaw.split(',').map(tag => tag.trim()).filter(Boolean).forEach(tag => formData.append("tags[]", tag));
    }

    // Authors, numbered in the order the list shows them, the names apart
    let index = 0;
    authorCards().forEach(card => {
        const values = authorValues(card);
        if (!values.family_name.trim()) return;
        formData.append(`authors[${index}][given_name]`, values.given_name.trim());
        formData.append(`authors[${index}][family_name]`, values.family_name.trim());
        formData.append(`authors[${index}][affiliation]`, values.affiliation.trim());
        formData.append(`authors[${index}][orcid]`, values.orcid.trim());
        if (values.myself) formData.append(`authors[${index}][myself]`, '1');
        index++;
    });
    // The depositor's declaration that the co-authors know (D18).
    if (document.getElementById('authorsDeclared')?.checked) {
        formData.append("authors_declared", "1");
    }

    return formData;
}

// What went wrong, from the route's JSON answer or its text.
async function failureMessage(response) {
    const text = await response.text();
    try {
        const result = JSON.parse(text);
        if (result.message || result.error) return result.message || result.error;
        return JSON.stringify(result);
    } catch (e) {
        return text ? text.substring(0, 300) : `HTTP ${response.status}`;
    }
}

// How long the hub takes per file to make the dataset, measured (RU-02):
// about 20 ms each, so 15,000 files take some five minutes in one request,
// which nginx and gunicorn give up to ten (NGINX_LONG_REQUEST_TIMEOUT).
const SECONDS_PER_FILE = 0.02;

// Under the buttons while the dataset is saved: how long a big one takes,
// so nobody closes the page thinking it hung. Nothing for a small one.
function savingNote(text) {
    let note = document.getElementById('dataset-saving-note');
    if (!note) {
        const anchor = document.querySelector('[data-stepper-action="submit"]')?.closest('.d-flex, div');
        if (!anchor) return;
        note = document.createElement('p');
        note.id = 'dataset-saving-note';
        note.className = 'small text-body-secondary mt-2 mb-0 w-100';
        note.setAttribute('role', 'status');
        anchor.after(note);
    }
    note.textContent = text;
    note.classList.toggle('d-none', !text);
}

function stagedFiles() {
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    const provider = registry ? registry.provider() : null;
    return provider ? provider.files().filter((file) => file.status === 'success').length : 0;
}

function waitFor(count) {
    const seconds = count * SECONDS_PER_FILE;
    if (seconds < 20) return '';
    const minutes = Math.max(1, Math.round(seconds / 60));
    const files = count.toLocaleString();
    const time = seconds < 60 ? 'under a minute' : `about ${minutes} minute${minutes > 1 ? 's' : ''}`;
    return `Saving ${files} files takes ${time}. Keep this page open, your datasets open when it is done.`;
}

// A dataset of many files is created in the background (background.py,
// RU-02): the server answers 202 with the address of its progress, asked
// here every two seconds until it is done or failed.
const PROGRESS_EVERY_MS = 2000;

function wait(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

async function followCreation(progressUrl) {
    for (;;) {
        await wait(PROGRESS_EVERY_MS);
        const response = await fetch(progressUrl, { headers: { 'Accept': 'application/json' } });
        if (!response.ok) throw new Error(await failureMessage(response));
        const state = await response.json();
        if (state.state === 'failed') throw new Error(state.error);
        if (state.state === 'done') return state;
        if (state.total) {
            const done = (state.done || 0).toLocaleString();
            savingNote(`Saving the files: ${done} of ${state.total.toLocaleString()}. Keep this page open.`);
        }
    }
}

export function initializeSubmit() {
    const submitBtn = document.querySelector('[data-stepper-action="submit"]');
    const continueBtn = document.querySelector('[data-stepper-action="next"]');
    if (!submitBtn) return;
    const config = formConfig();

    submitBtn.addEventListener('click', async function (event) {
        event.preventDefault();
        hideError();

        const duplicate = findDuplicateAuthor();
        if (duplicate) {
            showError(duplicate);
            return;
        }
        const anonymous = document.querySelector('input[name="dataset_type"]:checked')?.value === 'anonymous';
        if (!anonymous && !declarationGiven()) {
            showError("Confirm that you may credit your co-authors, in the authors' step.");
            return;
        }

        // Show the wait and lock the buttons
        const originalHTML = submitBtn.innerHTML;
        submitBtn.disabled = true;
        if (continueBtn) continueBtn.disabled = true;
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Saving...';
        savingNote(config.isEdit ? '' : waitFor(stagedFiles()));

        try {
            const response = await window.SPLENT.fetch(config.submitUrl, {
                method: "POST",
                body: buildFormData(),
                headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
            });

            if (response.status === 202) {
                const started = await response.json();
                const done = await followCreation(started.progress_url);
                forgetForm();
                window.location.href = done.list_url || config.listUrl;
                return;
            }
            if (response.ok) {
                forgetForm();
                window.location.href = config.listUrl;
                return;
            }
            const message = await failureMessage(response);
            showError(config.isEdit ? `The changes were not saved. ${message}` : `The dataset was not created. ${message}`);
        } catch (error) {
            console.error("Error on submit:", error);
            // A creation that failed in the background says why; a request
            // that never got an answer did not reach the hub.
            showError(error instanceof TypeError || !error.message
                ? 'The hub could not be reached. Check your connection and try again. What you wrote is kept in this tab.'
                : `The dataset was not created. ${error.message}`);
        } finally {
            savingNote('');
            // Restore button state
            submitBtn.innerHTML = originalHTML;
            submitBtn.disabled = false;
            if (continueBtn) continueBtn.disabled = false;
        }
    });
}
