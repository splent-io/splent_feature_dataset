// The files of the edit form's last step. A draft, a version draft among
// them (DL-4), replaces one of its files in place (.js-replace-uvl, the
// name version 2.12 gave it) and removes one (.js-remove-file); the files it adds come with the
// form, from the upload zone. A published dataset opens its version draft
// with a plain form, which publishes nothing.
// What the routes answer goes in as text.

function say(element, message, tone) {
    if (!element) return;
    element.replaceChildren();
    const line = document.createElement('span');
    line.className = `text-${tone}`;
    line.textContent = message;
    element.append(line);
}

async function post(url, file) {
    const body = new FormData();
    body.append('file', file);
    // SPLENT.fetch sends the page's CSRF token.
    const response = await window.SPLENT.fetch(url, {
        method: 'POST',
        body,
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
    });
    let result = {};
    try {
        result = await response.json();
    } catch (error) {
        result = {};
    }
    return { ok: response.ok, result };
}

function initializeReplace() {
    const message = document.getElementById('uvl-replace-msg');
    document.querySelectorAll('.js-replace-uvl').forEach((input) => {
        input.addEventListener('change', async () => {
            const file = input.files[0];
            if (!file) return;
            say(message, `Replacing with ${file.name}…`, 'muted');
            try {
                const { ok, result } = await post(input.dataset.replaceUrl, file);
                if (ok) {
                    say(message, `${result.message}. Reloading…`, 'success');
                    setTimeout(() => window.location.reload(), 900);
                } else {
                    say(message, result.message || 'Replace failed', 'danger');
                }
            } catch (error) {
                say(message, 'Network error', 'danger');
            }
        });
    });
}

function initializeRemove() {
    const message = document.getElementById('uvl-replace-msg');
    document.querySelectorAll('.js-remove-file').forEach((button) => {
        button.addEventListener('click', async () => {
            if (!window.confirm(`Remove ${button.dataset.fileName} from this draft?`)) return;
            say(message, `Removing ${button.dataset.fileName}…`, 'muted');
            try {
                const response = await window.SPLENT.fetch(button.dataset.removeUrl, {
                    method: 'POST',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                let result = {};
                try {
                    result = await response.json();
                } catch (error) {
                    result = {};
                }
                if (response.ok) {
                    say(message, `${result.message}. Reloading…`, 'success');
                    setTimeout(() => window.location.reload(), 900);
                } else {
                    say(message, result.message || 'Remove failed', 'danger');
                }
            } catch (error) {
                say(message, 'Network error', 'danger');
            }
        });
    });
}

export function initializeEditFiles() {
    initializeReplace();
    initializeRemove();
}
