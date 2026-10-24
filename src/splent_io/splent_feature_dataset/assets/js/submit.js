import tinymce from 'tinymce';

import { findDuplicateAuthor } from './authors.js';
import { formConfig } from './config.js';
import { hideError, showError } from './errors.js';

// The upload provider (hubfile's zone), through the contract.
function uploadProvider() {
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    return registry ? registry.provider() : null;
}

// The form's fields as the upload and the edit routes read them. The files
// are not among them: the upload provider has staged them on the server,
// and the form names the ones the dataset takes, its manifest.
function buildFormData(isEdit) {
    const formData = new FormData();

    const provider = uploadProvider();
    if (!isEdit && provider && typeof provider.manifest === 'function') {
        const manifest = provider.manifest();
        formData.append("upload_id", manifest.upload_id || '');
        (manifest.parts || []).forEach(part => formData.append("upload_parts[]", part));
    }

    // Dataset type
    const datasetType = document.querySelector('input[name="dataset_type"]:checked')?.value || 'draft';
    formData.append("dataset_type", datasetType);

    // Dataset fields
    formData.append("title", document.querySelector('input[name="title"]')?.value || '');
    formData.append("description", tinymce.get("dataset_editor")?.getContent() || '');
    formData.append("publication_type", document.querySelector('select[name="publication_type"]')?.value || '');
    formData.append("publication_doi", document.querySelector('input[name="publication_doi"]')?.value || '');

    // Tags, Tagify's JSON, or a plain comma separated list without it
    const tagsRaw = document.querySelector("#tags")?.value || '';
    try {
        JSON.parse(tagsRaw).forEach(tag => formData.append("tags[]", tag.value));
    } catch (e) {
        tagsRaw.split(',').map(tag => tag.trim()).filter(Boolean).forEach(tag => formData.append("tags[]", tag));
    }

    // Authors, numbered in the order the list shows them
    let index = 0;
    document.querySelectorAll('#authors-container .dataset-author').forEach(card => {
        const name = card.querySelector('input[name$="[name]"]')?.value.trim() || '';
        if (!name) return;
        formData.append(`authors[${index}][name]`, name);
        formData.append(`authors[${index}][affiliation]`, card.querySelector('input[name$="[affiliation]"]')?.value.trim() || '');
        formData.append(`authors[${index}][orcid]`, card.querySelector('input[name$="[orcid]"]')?.value.trim() || '');
        index++;
    });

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

export function initializeSubmit() {
    const submitBtn = document.querySelector('[data-stepper-action="submit"]');
    const continueBtn = document.querySelector('[data-stepper-action="next"]');
    if (!submitBtn) return;
    const config = formConfig();

    submitBtn.addEventListener('click', async function (event) {
        event.preventDefault();
        hideError();

        if (config.isEdit) {
            const duplicate = findDuplicateAuthor();
            if (duplicate) {
                showError(duplicate);
                return;
            }
        }

        // Show the wait and lock the buttons
        const originalHTML = submitBtn.innerHTML;
        submitBtn.disabled = true;
        if (continueBtn) continueBtn.disabled = true;
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Please wait...';

        try {
            const response = await fetch(config.submitUrl, {
                method: "POST",
                body: buildFormData(config.isEdit),
                headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
            });

            if (response.ok) {
                window.location.href = config.listUrl;
                return;
            }
            const message = await failureMessage(response);
            showError(config.isEdit ? `Error updating dataset: ${message}` : `Error creating dataset: ${message}`);
        } catch (error) {
            console.error("Error on submit:", error);
            showError(error?.message || "Error connecting to the server. Please try again.");
        } finally {
            // Restore button state
            submitBtn.innerHTML = originalHTML;
            submitBtn.disabled = false;
            if (continueBtn) continueBtn.disabled = false;
        }
    });
}
