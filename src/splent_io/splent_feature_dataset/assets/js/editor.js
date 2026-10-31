// The description of the upload and edit forms (D21): a textarea of
// Markdown, and its preview, which the server renders with the sanitiser
// the dataset page draws the description with (dataset.preview_description).
// The preview's markup is that sanitiser's, parsed here in a document of its
// own, where no script runs and nothing loads, before its nodes move into
// the page, as explore draws a description.

const SOURCE = '#dataset_editor';
const PREVIEW = '#dataset_editor_preview';

export function descriptionField() {
    return document.querySelector(SOURCE);
}

// The description as it will be sent, without the blanks around it.
export function descriptionText() {
    return descriptionField()?.value.trim() || '';
}

function fill(preview, html) {
    const parsed = new DOMParser().parseFromString(html || '', 'text/html');
    preview.replaceChildren(...parsed.body.childNodes);
}

async function render(url, text) {
    const body = new FormData();
    body.append('description', text);
    const response = await window.SPLENT.fetch(url, { method: 'POST', body });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(answer.error || answer.message || response.statusText);
    return answer.html || '';
}

// Draws the description into target as the dataset page will show it, for
// the summary step. Its text stays as it is when the preview fails, and a
// call that a later one overtook leaves target to the later one.
let lastDraw = 0;
export async function drawDescription(target, text) {
    const editor = descriptionField()?.closest('[data-preview-url]');
    if (!target || !editor || !text) return;
    const draw = ++lastDraw;
    try {
        const html = await render(editor.dataset.previewUrl, text);
        if (draw === lastDraw && html) fill(target, html);
    } catch (error) {
        // The text the summary already shows stands.
    }
}

export function initializeDescriptionEditor() {
    const source = descriptionField();
    const preview = document.querySelector(PREVIEW);
    const editor = source?.closest('[data-preview-url]');
    if (!source || !preview || !editor) return;

    const buttons = editor.querySelectorAll('[data-description-mode]');
    const show = (mode) => {
        buttons.forEach((button) => {
            const active = button.dataset.descriptionMode === mode;
            button.classList.toggle('active', active);
            button.setAttribute('aria-pressed', String(active));
        });
        source.classList.toggle('d-none', mode !== 'write');
        editor.querySelector('markdown-toolbar')?.classList.toggle('d-none', mode !== 'write');
        preview.classList.toggle('d-none', mode !== 'preview');
    };

    buttons.forEach((button) => button.addEventListener('click', async () => {
        const mode = button.dataset.descriptionMode;
        show(mode);
        if (mode !== 'preview') {
            source.focus();
            return;
        }
        preview.textContent = 'Rendering…';
        try {
            fill(preview, await render(editor.dataset.previewUrl, source.value));
            if (!preview.childNodes.length) preview.textContent = 'Nothing to preview.';
        } catch (error) {
            preview.textContent = `The preview could not be drawn: ${error.message}`;
        }
    }));
}
