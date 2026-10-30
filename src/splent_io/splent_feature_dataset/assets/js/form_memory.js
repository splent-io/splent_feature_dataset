// The upload and edit forms remember what was typed in them, so a reload, the
// browser's back button or a crash does not lose it (UXA-52).
//
// - What the fields hold (the type, the title, the description, the
//   publication's type and DOI, the tags, the authors and the declaration)
//   is kept in sessionStorage as it is typed, under the page's address: this
//   tab only, gone when the tab is.
// - The files are on the server already, staged in the form's upload for a
//   day: the memory keeps the upload's id, and coming back asks the page for
//   them again (/datasets/upload?upload=<id>).
// - Coming back to the form with something kept offers to restore it or to
//   start over, in a box over the steps.
// - Leaving the page with changes not saved asks first (beforeunload), and a
//   saved form forgets what it kept (forgetForm, from submit.js).

import { addAuthor, authorCards, authorValues } from './authors.js';
import { descriptionField } from './editor.js';

const KEY = `dataset-form:${window.location.pathname}`;
const RESTORE = `${KEY}:restore`;
let dirty = false;
let leaving = false;
let timer = null;

const field = (selector) => document.querySelector(selector);

function uploadId() {
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    const provider = registry ? registry.provider() : null;
    if (!provider) return null;
    const manifest = provider.manifest();
    return manifest.parts && manifest.parts.length ? manifest.upload_id : null;
}

function capture() {
    return {
        saved_at: new Date().toISOString(),
        dataset_type: field('input[name="dataset_type"]:checked')?.value || null,
        title: field('input[name="title"]')?.value || '',
        description: descriptionField()?.value || '',
        publication_type: field('select[name="publication_type"]')?.value || '',
        publication_doi: field('input[name="publication_doi"]')?.value || '',
        tags: field('#tags')?.value || '',
        authors: authorCards().map(authorValues),
        declared: Boolean(field('#authorsDeclared')?.checked),
        upload_id: uploadId(),
    };
}

function save() {
    try {
        window.sessionStorage.setItem(KEY, JSON.stringify(capture()));
    } catch (error) {
        // Storage full or blocked: the form still works, unremembered.
    }
}

function changed() {
    dirty = true;
    clearTimeout(timer);
    timer = setTimeout(save, 400);
}

function kept() {
    try {
        return JSON.parse(window.sessionStorage.getItem(KEY) || 'null');
    } catch (error) {
        return null;
    }
}

export function forgetForm() {
    leaving = true;
    try {
        window.sessionStorage.removeItem(KEY);
        window.sessionStorage.removeItem(RESTORE);
    } catch (error) {
        // Nothing to forget.
    }
}

function setValue(element, value) {
    if (!element || value === undefined || value === null) return;
    element.value = value;
    element.dispatchEvent(new Event('input', { bubbles: true }));
    element.dispatchEvent(new Event('change', { bubbles: true }));
}

function apply(memory) {
    if (memory.dataset_type) {
        const radio = field(`input[name="dataset_type"][value="${CSS.escape(memory.dataset_type)}"]`);
        if (radio && !radio.disabled) radio.click();
    }
    setValue(field('input[name="title"]'), memory.title);
    setValue(descriptionField(), memory.description);
    setValue(field('select[name="publication_type"]'), memory.publication_type);
    setValue(field('input[name="publication_doi"]'), memory.publication_doi);
    const tags = field('#tags');
    if (tags && memory.tags) {
        if (tags.__tagify) {
            tags.__tagify.removeAllTags();
            try {
                tags.__tagify.addTags(JSON.parse(memory.tags).map((tag) => tag.value));
            } catch (error) {
                tags.__tagify.addTags(memory.tags);
            }
        } else {
            setValue(tags, memory.tags);
        }
    }
    if (Array.isArray(memory.authors) && memory.authors.length) {
        authorCards().forEach((card) => card.remove());
        memory.authors.forEach((values) => addAuthor(values));
    }
    const declared = field('#authorsDeclared');
    if (declared && declared.checked !== Boolean(memory.declared)) declared.click();
    dirty = true;
}

function offer(memory) {
    const root = document.getElementById('stepper_upload_dataset');
    if (!root) return;
    const box = document.createElement('div');
    box.className = 'alert alert-info d-flex flex-wrap align-items-center justify-content-between gap-2 mb-4';
    box.setAttribute('role', 'status');
    const when = new Date(memory.saved_at);
    const text = document.createElement('span');
    text.textContent = `This tab kept what you were writing at ${when.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`;
    const actions = document.createElement('span');
    actions.className = 'd-flex gap-2';
    const restore = document.createElement('button');
    restore.type = 'button';
    restore.className = 'btn btn-sm btn-primary';
    restore.textContent = 'Restore it';
    const discard = document.createElement('button');
    discard.type = 'button';
    discard.className = 'btn btn-sm btn-outline-secondary';
    discard.textContent = 'Start over';
    actions.append(restore, discard);
    box.append(text, actions);
    root.before(box);

    restore.addEventListener('click', () => {
        const here = new URL(window.location.href);
        // The files are the upload's, on the server: the page draws them
        // again when it is asked for that upload.
        if (memory.upload_id && here.searchParams.get('upload') !== memory.upload_id) {
            window.sessionStorage.setItem(RESTORE, '1');
            here.searchParams.set('upload', memory.upload_id);
            leaving = true;
            window.location.assign(here.toString());
            return;
        }
        apply(memory);
        box.remove();
    });
    discard.addEventListener('click', () => {
        forgetForm();
        leaving = false;
        box.remove();
    });
}

export function initializeFormMemory() {
    const form = document.getElementById('stepper_upload_dataset');
    if (!form) return;

    const memory = kept();
    if (memory) {
        if (window.sessionStorage.getItem(RESTORE)) {
            window.sessionStorage.removeItem(RESTORE);
            apply(memory);
        } else {
            offer(memory);
        }
    }

    form.addEventListener('input', changed);
    form.addEventListener('change', changed);
    document.addEventListener('dataset:upload-change', changed);

    window.addEventListener('beforeunload', (event) => {
        if (!dirty || leaving) return;
        save();
        event.preventDefault();
        event.returnValue = '';
    });
}
