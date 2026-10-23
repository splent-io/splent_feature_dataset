import Mustache from 'mustache';
import Sortable from 'sortablejs';

import { formConfig } from './config.js';
import { hideError, showError } from './errors.js';

// Configure Mustache delimiters
Mustache.tags = ['[[', ']]'];

// The signed-in user's own profile, served by the profile feature.
const PROFILE_ME_URL = '/api/v1/profile/me';

// ----------------- VALIDATORS -----------------

function validateNameInput(input) {
    const value = input.value.trim();
    if (value.length < 2) {
        showFieldError(input, "Name must have at least 2 characters");
    } else if (value.length > 120) {
        showFieldError(input, "Name too long (max 120 chars)");
    } else {
        clearFieldError(input);
    }
}

function validateAffiliationInput(input) {
    const value = input.value.trim();
    if (value.length > 120) {
        showFieldError(input, "Affiliation too long (max 120 chars)");
    } else {
        clearFieldError(input);
    }
}

async function validateOrcidInput(input) {
    const value = input.value.trim();

    if (value === "") {
        clearFieldError(input); // empty is valid
        return true;
    }

    // Standard ORCID format with dashes
    const regex = /^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$/;
    if (!regex.test(value)) {
        showFieldError(input, "Invalid ORCID format (expected 0000-0000-0000-0000)");
        return false;
    }

    // Check against the public ORCID API
    try {
        const res = await fetch(`https://pub.orcid.org/v3.0/${value}`, {
            headers: { "Accept": "application/json" }
        });

        if (res.status === 200) {
            clearFieldError(input);
            return true;
        } else {
            showFieldError(input, "ORCID not found");
            return false;
        }
    } catch (err) {
        showFieldError(input, "Error contacting ORCID");
        return false;
    }
}


// ----------------- ERROR HELPERS -----------------

function showFieldError(input, message) {
    input.classList.add("is-invalid");
    let feedback = input.nextElementSibling;
    if (feedback && feedback.classList.contains("invalid-feedback")) {
        feedback.textContent = message;
    }
}

function clearFieldError(input) {
    input.classList.remove("is-invalid");
    let feedback = input.nextElementSibling;
    if (feedback && feedback.classList.contains("invalid-feedback")) {
        feedback.textContent = "";
    }
}

// ----------------- VALIDATE ALL AUTHORS -----------------

export async function validateAllAuthors() {
    let isValid = true;

    // Validate names
    document.querySelectorAll("#authors-container .author-name").forEach(input => {
        validateNameInput(input);
        if (input.classList.contains("is-invalid")) isValid = false;
    });

    // Validate affiliations
    document.querySelectorAll("#authors-container .author-affiliation").forEach(input => {
        validateAffiliationInput(input);
        if (input.classList.contains("is-invalid")) isValid = false;
    });

    // Validate ORCID (async because it queries the API)
    for (const input of document.querySelectorAll("#authors-container .orcid-input")) {
        const valid = await validateOrcidInput(input);
        if (!valid) isValid = false;
    }

    return isValid;
}

// ----------------- DUPLICATES -----------------

function normalizeText(value) {
    return String(value || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function normalizeOrcid(value) {
    return String(value || '').trim().replace(/^https?:\/\/orcid\.org\//i, '').toUpperCase();
}

function authorValues(card) {
    return {
        name: card.querySelector('input[name$="[name]"]')?.value,
        affiliation: card.querySelector('input[name$="[affiliation]"]')?.value,
        orcid: card.querySelector('input[name$="[orcid]"]')?.value,
    };
}

// What is wrong when two authors of the list are the same person, or "": the
// same ORCID, or with no ORCID the same name and affiliation.
export function findDuplicateAuthor() {
    const seenNameOrcid = new Set();
    const seenOrcid = new Set();
    const seenNameAffiliation = new Set();

    for (const card of document.querySelectorAll('#authors-container .dataset-author')) {
        const values = authorValues(card);
        const name = normalizeText(values.name);
        const affiliation = normalizeText(values.affiliation);
        const orcid = normalizeOrcid(values.orcid);
        if (!name) continue;

        if (orcid) {
            if (seenNameOrcid.has(`${name}|${orcid}`)) return 'Duplicate author: same name and ORCID.';
            seenNameOrcid.add(`${name}|${orcid}`);
            if (seenOrcid.has(orcid)) return 'Duplicate author: ORCID is already in the list.';
            seenOrcid.add(orcid);
        } else {
            if (seenNameAffiliation.has(`${name}|${affiliation}`)) return 'Duplicate author: same name and affiliation.';
            seenNameAffiliation.add(`${name}|${affiliation}`);
        }
    }
    return '';
}

// Whether someone with these values is already in the list: the same ORCID,
// or the same name and affiliation.
function isListed(person) {
    const orcid = normalizeOrcid(person.orcid);
    const name = normalizeText(person.name);
    const affiliation = normalizeText(person.affiliation);
    return Array.from(document.querySelectorAll('#authors-container .dataset-author')).some((card) => {
        const values = authorValues(card);
        return (orcid && normalizeOrcid(values.orcid) === orcid)
            || (normalizeText(values.name) === name && normalizeText(values.affiliation) === affiliation);
    });
}

// ----------------- AUTHORS LOGIC (Mustache, buttons, drag & drop) -----------------

// Generate a unique ID for HTML IDs (not used in form field names)
function generateUniqueId() {
    return '_' + Math.random().toString(36).slice(2, 11);
}

// Global index counter for authors (used in name attributes)
let authorIndex = 0;

// Adds an author block to the list, filled with values, and returns its id.
// The values go in through the inputs, never through the markup.
export function addAuthor(values = {}) {
    const uniqueId = generateUniqueId();
    const template = document.getElementById('author-template').innerHTML;
    const rendered = Mustache.render(template, {
        id: uniqueId,
        nameField: `authors[${authorIndex}][name]`,
        affiliationField: `authors[${authorIndex}][affiliation]`,
        orcidField: `authors[${authorIndex}][orcid]`
    });
    document.getElementById('authors-container').insertAdjacentHTML('beforeend', rendered);
    authorIndex++;

    const card = document.getElementById(`author-${uniqueId}`);
    card.querySelector('.author-name').value = values.name || '';
    card.querySelector('.author-affiliation').value = values.affiliation || '';
    card.querySelector('.orcid-input').value = values.orcid || '';
    return uniqueId;
}

export function initializeAuthors() {
    const container = document.getElementById('authors-container');
    if (!container) return;

    // The authors the dataset already has, in the edit form.
    (formConfig().authors || []).forEach((author) => addAuthor(author));

    // "Add author" button
    document.getElementById('add-author-btn').addEventListener('click', () => addAuthor());

    // "Remove author" button
    container.addEventListener('click', function (e) {
        const button = e.target.closest('.remove-author');
        if (!button) return;
        const authorId = button.getAttribute('data-id');
        document.getElementById(`author-${authorId}`)?.remove();

        // If the deletion targets the "myself" block, re-enable its button.
        const myselfBtn = document.getElementById('add-myself-btn');
        if (myselfBtn.dataset.myselfId === authorId) {
            myselfBtn.disabled = false;
            delete myselfBtn.dataset.myselfId;
        }
    });

    // Drag & drop, by the handle of each block. The order of the blocks is
    // the order of the authors: submit.js numbers them as they stand.
    new Sortable(container, {
        handle: '.draggable-handle',
        draggable: '.dataset-author',
        animation: 150,
        ghostClass: 'dataset-author-ghost',
    });

    // "Add myself" button
    document.getElementById('add-myself-btn').addEventListener('click', async function () {
        const btn = this;
        try {
            // The profile feature answers with name, surname, orcid and
            // affiliation. A product without it answers 404, and the button
            // then adds an empty author block for the user to fill in.
            const res = await fetch(PROFILE_ME_URL, { headers: { "Accept": "application/json" } });
            let data = {};
            if (res.ok) {
                data = await res.json();
            } else if (res.status !== 404) {
                const text = await res.text();
                throw new Error(`Backend error ${res.status}: ${text}`);
            }

            const me = {
                name: [data.name, data.surname].filter(Boolean).join(' '),
                affiliation: data.affiliation || '',
                orcid: data.orcid || '',
            };
            if (me.name && isListed(me)) {
                showError('You are already in the author list.');
                return;
            }
            hideError();

            // Disable the "myself" button until the block is removed.
            btn.dataset.myselfId = addAuthor(me);
            btn.disabled = true;
        } catch (err) {
            console.error("Add myself failed:", err);
            showError(`Error fetching your profile: ${err.message}`);
        }
    });

    // Blur validation
    document.addEventListener("blur", (e) => {
        if (e.target.classList.contains("author-name")) {
            validateNameInput(e.target);
        }
        if (e.target.classList.contains("author-affiliation")) {
            validateAffiliationInput(e.target);
        }
        if (e.target.classList.contains("orcid-input")) {
            // Run the full validation (format + API).
            validateAllAuthors();
        }
    }, true);
}
