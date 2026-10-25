import Tagify from '@yaireo/tagify';
import '@yaireo/tagify/dist/tagify.css';

// The tags of the dataset, typed one by one. Tagify keeps the input's value
// as JSON ([{"value": "uvl"}, ...]), which submit.js and the summary read.
// Its stylesheet goes into the bundle's dist/dataset.css, which the form's
// page links.
export function initializeTagify() {
    const input = document.querySelector('#tags');
    if (input) new Tagify(input);
}
