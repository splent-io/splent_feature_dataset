import Mustache from 'mustache';
import Sortable from 'sortablejs';

import { formConfig } from './config.js';
import { hideError, showError } from './errors.js';

// Configure Mustache delimiters
Mustache.tags = ['[[', ']]'];

// The signed-in user's own profile, served by the profile feature.
const PROFILE_ME_URL = '/api/v1/profile/me';

// The checks of the server's AuthorValidator (authors.py), made here first
// so the step says what is wrong before the form is sent. Nothing leaves the
// page: whether orcid.org knows an iD is the server's to ask, after the
// credit is saved, and it never refuses one for it (DL-5).
const FIELD_MAX_LENGTH = 120;
const ORCID_SHAPE = /^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$/;

// ----------------- ORCID, OFFLINE -----------------

export function normalizeOrcid(value) {
    return String(value || '').trim().replace(/^https?:\/\/(www\.)?orcid\.org\//i, '').replace(/\/+$/, '').toUpperCase();
}

// The check digit of ISO 7064 11-2 that ends every ORCID iD.
export function orcidChecksumOk(orcid) {
    const digits = orcid.replace(/-/g, '');
    if (!/^\d{15}[\dX]$/.test(digits)) return false;
    let total = 0;
    for (let i = 0; i < 15; i++) total = (total + Number(digits[i])) * 2;
    const result = (12 - (total % 11)) % 11;
    return digits[15] === (result === 10 ? 'X' : String(result));
}

// ----------------- VALIDATORS -----------------

function validateNameInput(input) {
    const value = input.value.trim();
    if (!value) {
        showFieldError(input, "Give the author's family names, or the name of an organization");
    } else if (value.length > FIELD_MAX_LENGTH) {
        showFieldError(input, `Too long (max ${FIELD_MAX_LENGTH} chars)`);
    } else {
        clearFieldError(input);
    }
}

function validateLengthInput(input) {
    if (input.value.trim().length > FIELD_MAX_LENGTH) {
        showFieldError(input, `Too long (max ${FIELD_MAX_LENGTH} chars)`);
    } else {
        clearFieldError(input);
    }
}

function validateOrcidInput(input) {
    const value = normalizeOrcid(input.value);
    if (!value) {
        clearFieldError(input);
        return true;
    }
    if (!ORCID_SHAPE.test(value)) {
        showFieldError(input, "Invalid ORCID format (expected 0000-0000-0000-0000)");
        return false;
    }
    if (!orcidChecksumOk(value)) {
        showFieldError(input, "This is not an ORCID iD: its last digit does not match");
        return false;
    }
    clearFieldError(input);
    return true;
}

// ----------------- ERROR HELPERS -----------------

function showFieldError(input, message) {
    input.classList.add("is-invalid");
    const feedback = input.nextElementSibling;
    if (feedback && feedback.classList.contains("invalid-feedback")) {
        feedback.textContent = message;
    }
}

function clearFieldError(input) {
    input.classList.remove("is-invalid");
    const feedback = input.nextElementSibling;
    if (feedback && feedback.classList.contains("invalid-feedback")) {
        feedback.textContent = "";
    }
}

// ----------------- VALIDATE ALL AUTHORS -----------------

export function validateAllAuthors() {
    let isValid = true;
    const container = document.getElementById('authors-container');
    if (!container) return true;
    container.querySelectorAll(".author-name").forEach((input) => {
        validateNameInput(input);
        if (input.classList.contains("is-invalid")) isValid = false;
    });
    container.querySelectorAll(".author-given-name, .author-affiliation").forEach((input) => {
        validateLengthInput(input);
        if (input.classList.contains("is-invalid")) isValid = false;
    });
    container.querySelectorAll(".orcid-input").forEach((input) => {
        if (!validateOrcidInput(input)) isValid = false;
    });
    return isValid;
}

// ----------------- WHO THE CREDIT NAMES -----------------

function normalizeText(value) {
    return String(value || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

// The credit an author card says: "Family, Given", or the name as written.
export function creditName(given, family) {
    const g = String(given || '').trim();
    const f = String(family || '').trim();
    return g ? `${f}, ${g}` : f;
}

export function authorValues(card) {
    const given = card.querySelector('.author-given-name')?.value || '';
    const family = card.querySelector('.author-name')?.value || '';
    return {
        given_name: given,
        family_name: family,
        name: creditName(given, family),
        affiliation: card.querySelector('.author-affiliation')?.value || '',
        orcid: card.querySelector('.orcid-input')?.value || '',
        myself: card.querySelector('.author-myself')?.value === '1',
    };
}

// The authors of the form, in order: not the one removed a moment ago,
// which waits for its Undo (removeAuthor).
export function authorCards() {
    return Array.from(document.querySelectorAll('#authors-container .dataset-author:not([data-removed])'));
}

// "Author 1", "Author 2"... on each block, and the arrow buttons named for
// the author they move.
function renumber() {
    const cards = authorCards();
    cards.forEach((card, index) => {
        const name = authorValues(card).name || `author ${index + 1}`;
        card.querySelector('.author-position').textContent = `Author ${index + 1}`;
        const up = card.querySelector('[data-move="up"]');
        const down = card.querySelector('[data-move="down"]');
        up.disabled = index === 0;
        down.disabled = index === cards.length - 1;
        up.setAttribute('aria-label', `Move ${name} up`);
        down.setAttribute('aria-label', `Move ${name} down`);
    });
}

// A polite line under the list, for what a move or a removal did.
function announce(text) {
    let live = document.getElementById('authors-live');
    if (!live) {
        live = document.createElement('div');
        live.id = 'authors-live';
        live.className = 'visually-hidden';
        live.setAttribute('aria-live', 'polite');
        document.getElementById('authors-container').after(live);
    }
    live.textContent = text;
}

function moveAuthor(card, direction) {
    const cards = authorCards();
    const index = cards.indexOf(card);
    const target = direction === 'up' ? cards[index - 1] : cards[index + 1];
    if (!target) return;
    if (direction === 'up') target.before(card);
    else target.after(card);
    renumber();
    const position = authorCards().indexOf(card) + 1;
    announce(`${authorValues(card).name || 'The author'} is now author ${position}.`);
    card.querySelector(`[data-move="${direction}"]`)?.focus();
}

// Removing hides the block for a few seconds, with an Undo, before it goes.
function removeAuthor(card, onGone) {
    const name = authorValues(card).name || 'The author';
    card.dataset.removed = '1';
    card.classList.add('d-none');
    const bar = document.createElement('div');
    bar.className = 'alert alert-secondary d-flex align-items-center justify-content-between gap-2 py-2 mb-3';
    bar.setAttribute('role', 'status');
    const text = document.createElement('span');
    text.textContent = `${name} was removed.`;
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.className = 'btn btn-sm btn-outline-secondary';
    undo.textContent = 'Undo';
    bar.append(text, undo);
    card.before(bar);
    undo.focus();
    const gone = setTimeout(() => {
        bar.remove();
        card.remove();
        onGone();
    }, 8000);
    undo.addEventListener('click', () => {
        clearTimeout(gone);
        bar.remove();
        delete card.dataset.removed;
        card.classList.remove('d-none');
        renumber();
        refreshDeclaration();
        card.querySelector('.remove-author')?.focus();
    });
    renumber();
    refreshDeclaration();
}

// What is wrong when two authors of the list are the same person, or "": the
// same ORCID, or with no ORCID the same name and affiliation.
export function findDuplicateAuthor() {
    const seenOrcid = new Set();
    const seenNameAffiliation = new Set();

    for (const card of authorCards()) {
        const values = authorValues(card);
        const name = normalizeText(values.name);
        const orcid = normalizeOrcid(values.orcid);
        if (!name) continue;
        if (orcid) {
            if (seenOrcid.has(orcid)) return 'Duplicate author: ORCID is already in the list.';
            seenOrcid.add(orcid);
        } else {
            const key = `${name}|${normalizeText(values.affiliation)}`;
            if (seenNameAffiliation.has(key)) return 'Duplicate author: same name and affiliation.';
            seenNameAffiliation.add(key);
        }
    }
    return '';
}

// Whether the list credits someone but the depositor: the declaration of the
// co-authors is asked then (D18).
export function hasCoAuthors() {
    return authorCards().some((card) => !authorValues(card).myself && authorValues(card).name.trim());
}

function refreshDeclaration() {
    const declaration = document.getElementById('authors-declaration');
    if (!declaration) return;
    declaration.classList.toggle('d-none', !hasCoAuthors());
}

// Whether the declaration is given, or not needed.
export function declarationGiven() {
    if (!hasCoAuthors()) return true;
    return Boolean(document.getElementById('authorsDeclared')?.checked);
}

// Whether someone with these values is already in the list: the same ORCID,
// or the same name and affiliation.
function isListed(person) {
    const orcid = normalizeOrcid(person.orcid);
    const name = normalizeText(person.name);
    const affiliation = normalizeText(person.affiliation);
    return authorCards().some((card) => {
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

function markMyself(card, myself) {
    card.querySelector('.author-myself').value = myself ? '1' : '';
    card.querySelector('.author-myself-badge')?.classList.toggle('d-none', !myself);
}

// Adds an author block to the list, filled with values, and returns its id.
// The values go in through the inputs, never through the markup. A credit
// whose names are not known apart shows whole, in the family names.
export function addAuthor(values = {}) {
    const uniqueId = generateUniqueId();
    const template = document.getElementById('author-template').innerHTML;
    const rendered = Mustache.render(template, {
        id: uniqueId,
        givenField: `authors[${authorIndex}][given_name]`,
        familyField: `authors[${authorIndex}][family_name]`,
        affiliationField: `authors[${authorIndex}][affiliation]`,
        orcidField: `authors[${authorIndex}][orcid]`,
        myselfField: `authors[${authorIndex}][myself]`,
    });
    document.getElementById('authors-container').insertAdjacentHTML('beforeend', rendered);
    authorIndex++;

    const card = document.getElementById(`author-${uniqueId}`);
    const known = values.family_name || values.given_name;
    card.querySelector('.author-given-name').value = known ? values.given_name || '' : '';
    card.querySelector('.author-name').value = known ? values.family_name || '' : values.name || '';
    card.querySelector('.author-affiliation').value = values.affiliation || '';
    card.querySelector('.orcid-input').value = values.orcid || '';
    card.querySelector('.orcid-unknown')?.classList.toggle('d-none', !values.orcid_unknown);
    markMyself(card, Boolean(values.myself));
    refreshDeclaration();
    renumber();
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
        const move = e.target.closest('.move-author');
        if (move) {
            moveAuthor(move.closest('.dataset-author'), move.dataset.move);
            return;
        }
        const button = e.target.closest('.remove-author');
        if (!button) return;
        const authorId = button.getAttribute('data-id');
        const card = document.getElementById(`author-${authorId}`);
        if (!card) return;
        removeAuthor(card, () => {
            // The "myself" block gone for good: its button comes back.
            const myselfBtn = document.getElementById('add-myself-btn');
            if (myselfBtn.dataset.myselfId === authorId) {
                myselfBtn.disabled = false;
                delete myselfBtn.dataset.myselfId;
            }
            refreshDeclaration();
        });
    });

    // Drag & drop, by the handle of each block. The order of the blocks is
    // the order of the authors: submit.js numbers them as they stand.
    new Sortable(container, {
        handle: '.draggable-handle',
        draggable: '.dataset-author',
        animation: 150,
        ghostClass: 'dataset-author-ghost',
        onEnd: renumber,
    });

    // "Add myself" button: the user's own credit, which stays theirs.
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
                given_name: data.surname ? data.name || '' : '',
                family_name: data.surname || data.name || '',
                affiliation: data.affiliation || '',
                orcid: data.orcid || '',
                myself: true,
            };
            me.name = creditName(me.given_name, me.family_name);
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

    container.addEventListener('input', () => {
        refreshDeclaration();
        renumber();
    });

    // Blur validation
    document.addEventListener("blur", (e) => {
        if (e.target.classList.contains("author-name")) {
            validateNameInput(e.target);
        }
        if (e.target.classList.contains("author-given-name") || e.target.classList.contains("author-affiliation")) {
            validateLengthInput(e.target);
        }
        if (e.target.classList.contains("orcid-input")) {
            validateOrcidInput(e.target);
            e.target.closest('.dataset-author')?.querySelector('.orcid-unknown')?.classList.add('d-none');
        }
    }, true);
}
