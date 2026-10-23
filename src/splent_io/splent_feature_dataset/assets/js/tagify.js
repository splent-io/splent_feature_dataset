import Tagify from '@yaireo/tagify';

// The tags of the dataset, typed one by one. Tagify keeps the input's value
// as JSON ([{"value": "uvl"}, ...]), which submit.js and the summary read.
// Its stylesheet is vendored with it and linked by the form's page.
export function initializeTagify() {
    const input = document.querySelector('#tags');
    if (input) new Tagify(input);
}
