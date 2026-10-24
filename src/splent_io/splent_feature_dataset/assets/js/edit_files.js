// The files of the edit form's last step. A draft replaces one of its files
// in place (.js-replace-uvl, uvlhub's name), and a published dataset uploads
// a new version (#js-new-version), which Zenodo publishes with a DOI of its
// own.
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
    const response = await fetch(url, {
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

function initializeNewVersion() {
    const input = document.getElementById('js-new-version');
    if (!input) return;
    const message = document.getElementById('uvl-version-msg');
    input.addEventListener('change', async () => {
        const file = input.files[0];
        if (!file) return;
        say(message, 'Publishing a new version… this can take a moment.', 'muted');
        try {
            const { ok, result } = await post(input.dataset.versionUrl, file);
            if (ok && result.status === 'submitted') {
                // Sent for review by the hub's policy (202): nothing is
                // published, and it is not changed while it waits, so My
                // datasets is where it shows.
                say(message, `${result.message} Opening My datasets…`, 'success');
                setTimeout(() => { window.location.href = input.dataset.listUrl; }, 1300);
            } else if (ok) {
                // Published with its DOI or the hub's own identifier, or still
                // being published when the page stopped waiting (202).
                const minted = result.doi ? `DOI ${result.doi}` : result.pid ? `ID ${result.pid}` : null;
                say(message, minted ? `Version ${result.version} published (${minted}). Opening it…` : `${result.message} Opening it…`, 'success');
                setTimeout(() => { window.location.href = `${input.dataset.editUrlPrefix}${result.dataset_id}`; }, 1300);
            } else {
                say(message, result.message || 'Failed to publish new version', 'danger');
            }
        } catch (error) {
            say(message, 'Network error', 'danger');
        }
    });
}

export function initializeEditFiles() {
    initializeReplace();
    initializeNewVersion();
}
