import { formConfig } from './config.js';

// SPLENT turns CSRF on for every POST: once this runs, the same-origin
// fetches of the page that change something carry the token header, the
// token the page writes in its settings.
export function initializeCsrfHeader() {
    const token = formConfig().csrfToken;
    const nativeFetch = window.fetch;
    window.fetch = function (input, init) {
        init = init || {};
        const url = typeof input === 'string' ? input : input.url;
        const method = (init.method || 'GET').toUpperCase();
        const sameOrigin = new URL(url, window.location.href).origin === window.location.origin;
        if (sameOrigin && method !== 'GET' && method !== 'HEAD') {
            const headers = new Headers(init.headers || {});
            if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', token);
            init.headers = headers;
        }
        return nativeFetch.call(this, input, init);
    };
}
