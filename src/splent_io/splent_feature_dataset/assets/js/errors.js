// The form's error box (#upload-error), under the steps. What it says goes in
// as text: a message may carry a file name or a server's answer.
//
// Each message says who showed it, and hiding asks for the same source, so
// the upload step clearing its own message leaves the one of the import from
// a URL, or of a failed submit, in place.

function box() {
    return document.getElementById('upload-error');
}

export function showError(message, source = 'form') {
    const element = box();
    if (!element) return;
    element.textContent = message;
    element.dataset.errorSource = source;
    element.classList.remove('d-none');
}

export function hideError(source = 'form') {
    const element = box();
    if (!element || element.classList.contains('d-none')) return;
    if (element.dataset.errorSource !== source) return;
    element.classList.add('d-none');
    element.textContent = '';
    delete element.dataset.errorSource;
}
