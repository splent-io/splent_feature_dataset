// <markdown-toolbar>, GitHub's, the bar over the description's textarea.
import '@github/markdown-toolbar-element';
import { initializeStepper } from './stepper.js';
import { initializeAuthors } from './authors.js';
import { initializeDescriptionEditor } from './editor.js';
import { initializeTagify } from './tagify.js';
import { initializeSummary } from './summary.js';
import { initializeSubmit } from './submit.js';
import { initializeEditFiles } from './edit_files.js';
import { initializeFormMemory } from './form_memory.js';

document.addEventListener('DOMContentLoaded', function () {
    initializeStepper();
    initializeAuthors();
    initializeDescriptionEditor();
    initializeTagify();
    initializeSummary();
    initializeSubmit();
    initializeEditFiles();
    // Last: it may fill what the others have drawn.
    initializeFormMemory();
});
