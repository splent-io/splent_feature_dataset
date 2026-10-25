import tinymce from 'tinymce';

import { authorCards, authorValues, declarationGiven, findDuplicateAuthor, validateAllAuthors } from './authors.js';
import { hideError, showError } from './errors.js';
import { Stepper } from './stepper_widget.js';
import { buildSummary } from './summary_view.js';

// The steps of the form. In the edit form the upload step stays in the page
// with data-stepper-skip, so the numbers are the same in both.
const STEP_TYPE = 1;
const STEP_UPLOAD = 2;
const STEP_INFO = 3;
const STEP_AUTHORS = 4;
const STEP_SUMMARY = 5;

let stepper = null;
let continueButton = null;

// The registry upload_contract.js defines, and the provider that registered
// in it (hubfile's dropzone), if any.
const uploads = () => (window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null);

function uploadProvider() {
    const registry = uploads();
    return registry ? registry.provider() : null;
}

// What the upload step knows of the files: how many there are, how many are
// staged on the server, and whether one failed or is still on its way.
function uploadState() {
    const provider = uploadProvider();
    const files = provider ? provider.files() : [];
    return {
        count: files.length,
        staged: files.filter((file) => file.status === 'success').length,
        errors: provider ? provider.hasErrors() : false,
        pending: files.some((file) => file.status === 'queued' || file.status === 'uploading'),
        messages: files.filter((file) => file.status === 'error' && file.message).map((file) => `${file.name}: ${file.message}`),
    };
}

function uploadsReady() {
    const state = uploadState();
    return state.count > 0 && !state.errors && !state.pending;
}

// Step logic handlers
const stepHandlers = {
    [STEP_TYPE]: {
        onEnter: () => toggleContinueButton(true),
    },
    [STEP_UPLOAD]: {
        onEnter: () => toggleContinueButton(uploadsReady()),
    },
    [STEP_INFO]: {
        onEnter: () => {
            validateStep3();
            initializeStep3Listeners();
        },
        onExit: () => removeStep3Listeners(),
    },
    [STEP_AUTHORS]: {
        onEnter: () => toggleContinueButton(true),
    },
    [STEP_SUMMARY]: {
        onEnter: () => getSummary(),
    },
};

function validateStep3() {
    const title = document.querySelector('input[name="title"]')?.value.trim();
    const description = tinymce.get('dataset_editor')?.getContent({ format: 'text' }).trim();
    toggleContinueButton(Boolean(title && description));
}

function initializeStep3Listeners() {
    document.querySelector('input[name="title"]')?.addEventListener('input', validateStep3);
    // The editor sends its own events, not the textarea's.
    const editor = tinymce.get('dataset_editor');
    if (editor) {
        editor.on('input', validateStep3);
        editor.on('keyup', validateStep3);
    }
}

function removeStep3Listeners() {
    document.querySelector('input[name="title"]')?.removeEventListener('input', validateStep3);
    const editor = tinymce.get('dataset_editor');
    if (editor) {
        editor.off('input', validateStep3);
        editor.off('keyup', validateStep3);
    }
}

function toggleContinueButton(enable) {
    continueButton.classList.toggle('disabled', !enable);
    continueButton.disabled = !enable;
}

function handleStepChange() {
    const currentStep = stepper.getCurrentStepIndex();
    const previousStep = stepper.getPreviousStepIndex();

    if (previousStep !== null) stepHandlers[previousStep]?.onExit?.();
    stepHandlers[currentStep]?.onEnter?.();
}

// Continue moves on once the step is valid.
async function handleNextStep(stepperObj) {
    const currentStep = stepperObj.getCurrentStepIndex();

    if (currentStep === STEP_UPLOAD && !uploadsReady()) {
        refreshUploadStep();
        return;
    }

    // An anonymous dataset names no authors, so the summary follows the info.
    if (currentStep === STEP_INFO) {
        const datasetType = document.querySelector('input[name="dataset_type"]:checked');
        if (datasetType?.value === 'zenodo_anonymous') {
            stepperObj.goTo(STEP_SUMMARY);
            return;
        }
    }

    // A dataset that names its authors names one at least (A11-08), each
    // of them once, and crediting anyone but oneself takes the declaration
    // that they know (D18).
    if (currentStep === STEP_AUTHORS) {
        if (authorCards().length === 0) {
            showError('Add one author at least: "Add myself" credits you.');
            return;
        }
        const duplicate = findDuplicateAuthor();
        if (duplicate) {
            showError(duplicate);
            return;
        }
        if (!validateAllAuthors()) return;
        if (!declarationGiven()) {
            showError('Confirm that you may credit your co-authors.');
            return;
        }
        hideError();
    }

    stepperObj.goNext();
}

// The upload step follows the provider: Continue waits for every file to be
// staged, the nav says how many are, and the error box lists the files that
// failed until they are removed.
function refreshUploadStep() {
    const state = uploadState();

    // A file may be a .zip of many models, so the nav counts files. What
    // the hub's files are called comes with the form (data-files-noun).
    const summary = document.getElementById('step_2_summary');
    if (summary) {
        const form = document.getElementById('stepper_upload_dataset');
        const noun = (form && form.dataset.filesNoun) || 'files';
        summary.textContent = state.staged > 0
            ? `${state.staged} file${state.staged > 1 ? 's' : ''} uploaded`
            : `No ${noun} uploaded yet`;
    }

    if (state.messages.length > 0) {
        showError(state.messages.join('\n'), 'upload');
    } else {
        hideError('upload');
    }

    if (stepper && stepper.getCurrentStepIndex() === STEP_UPLOAD) {
        toggleContinueButton(uploadsReady());
    }
}

export function initializeStepper() {
    const root = document.getElementById('stepper_upload_dataset');
    if (!root) return;

    stepper = new Stepper(root);
    continueButton = stepper.buttons.next;

    stepper.on('changed', handleStepChange);
    stepper.on('next', handleNextStep);
    stepper.on('previous', () => stepper.goPrevious());

    const registry = uploads();
    if (registry) {
        document.addEventListener(registry.CHANGE, refreshUploadStep);
        registry.whenReady(refreshUploadStep);
    }

    handleStepChange();
}

function getSummary() {
    const datasetTypeElement = document.querySelector('input[name="dataset_type"]:checked');
    const isAnonymousUpload = datasetTypeElement?.value === 'zenodo_anonymous';
    const datasetType = datasetTypeElement
        ? document.querySelector(`label[for="${datasetTypeElement.id}"] .dataset-type-label`)?.textContent.trim() || 'Not selected'
        : 'Not selected';

    const title = document.querySelector('input[name="title"]')?.value.trim() || 'No title provided';
    const description = tinymce.get('dataset_editor')?.getContent({ format: 'text' }).trim() || 'No description provided';

    const publicationTypeElement = document.querySelector('select[name="publication_type"]');
    const publicationType = publicationTypeElement
        ? publicationTypeElement.options[publicationTypeElement.selectedIndex]?.text.trim() || 'Not selected'
        : 'Not selected';

    const publicationDoi = document.querySelector('input[name="publication_doi"]')?.value.trim() || 'No DOI provided';

    const tagsInput = document.querySelector('input#tags');
    let tags = [];
    if (tagsInput?.value.trim()) {
        try {
            tags = JSON.parse(tagsInput.value).map((tag) => tag.value.trim());
        } catch (error) {
            tags = tagsInput.value.split(',').map((tag) => tag.trim()).filter(Boolean);
        }
    }

    const authors = authorCards().map((card) => {
        const values = authorValues(card);
        return {
            name: values.name.trim() || 'No name provided',
            affiliation: values.affiliation.trim() || 'No affiliation provided',
            orcid: values.orcid.trim() || 'No ORCID provided',
        };
    });

    document.getElementById('summary')?.replaceChildren(...buildSummary(document, {
        datasetType,
        isAnonymousUpload,
        title,
        description,
        publicationType,
        publicationDoi,
        tags,
        authors,
    }));
}
