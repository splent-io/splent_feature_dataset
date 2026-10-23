// The settings of the upload and edit form, which the page writes as JSON
// in #dataset-form-config: whether it edits a dataset, where it sends it,
// and the authors it already has.
let config = null;

export function formConfig() {
    if (config) return config;
    const node = document.getElementById('dataset-form-config');
    try {
        config = node ? JSON.parse(node.textContent) : {};
    } catch (error) {
        console.error('The form settings could not be read:', error);
        config = {};
    }
    return config;
}
