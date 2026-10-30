import { authorCards, authorValues, declarationGiven, findDuplicateAuthor, normalizeOrcid, validateAllAuthors } from './authors.js';
import { descriptionField, descriptionText, drawDescription } from './editor.js';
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
// Set by a Change button of the review: Continue then goes back to it.
let reviewing = false;
let continueLabel = '';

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
        onEnter: () => toggleContinueButton(true),
    },
    [STEP_INFO]: {
        onEnter: () => {
            toggleContinueButton(true);
            initializeStep3Listeners();
        },
        onExit: () => removeStep3Listeners(),
    },
    [STEP_AUTHORS]: {
        onEnter: () => toggleContinueButton(true),
    },
    [STEP_SUMMARY]: {
        onEnter: () => {
            reviewing = false;
            continueButton.textContent = continueLabel;
            getSummary();
        },
    },
};

// The info step's required fields: marked and said when Continue is pressed,
// cleared as each is filled. Returns whether the step may go on.
function validateStep3(mark = false) {
    const fields = [
        [document.querySelector('input[name="title"]'), 'Give the dataset a title.'],
        [descriptionField(), 'Describe the dataset: what its models are and where they come from.'],
    ];
    let first = null;
    fields.forEach(([field, message]) => {
        if (!field) return;
        const missing = !field.value.trim();
        if (!missing) {
            field.classList.remove('is-invalid');
            return;
        }
        if (!mark) return;
        field.classList.add('is-invalid');
        field.setAttribute('aria-invalid', 'true');
        let feedback = field.parentElement.querySelector(`.invalid-feedback[data-for="${field.id}"]`);
        if (!feedback) {
            feedback = document.createElement('div');
            feedback.className = 'invalid-feedback';
            feedback.dataset.for = field.id;
            feedback.id = `${field.id}_error`;
            field.after(feedback);
            field.setAttribute('aria-describedby', `${field.getAttribute('aria-describedby') || ''} ${feedback.id}`.trim());
        }
        feedback.textContent = message;
        first = first || field;
    });
    if (first) first.focus();
    return first === null;
}

const clearStep3 = () => validateStep3(false);

function initializeStep3Listeners() {
    document.querySelector('input[name="title"]')?.addEventListener('input', clearStep3);
    descriptionField()?.addEventListener('input', clearStep3);
}

function removeStep3Listeners() {
    document.querySelector('input[name="title"]')?.removeEventListener('input', clearStep3);
    descriptionField()?.removeEventListener('input', clearStep3);
}

function toggleContinueButton(enable) {
    continueButton.classList.toggle('disabled', !enable);
    continueButton.disabled = !enable;
}

const PAGE_TITLE = document.title;

// Where the reader is, said three ways: "Step 2 of 5" over the steps (the
// only line of them a phone shows), the window's title, and the focus,
// moved to the step's heading so a screen reader starts reading there.
function announceStep(moved) {
    const steps = [];
    for (let index = 1; index <= stepper.totalSteps; index += 1) {
        if (!stepper.isSkipped(index)) steps.push(index);
    }
    const position = steps.indexOf(stepper.getCurrentStepIndex()) + 1;
    const panel = stepper.panels[stepper.getCurrentStepIndex() - 1];
    const heading = panel?.querySelector('h2');
    const counter = document.getElementById('dataset_step_count');
    const where = `Step ${position} of ${steps.length}`;
    if (counter) counter.textContent = where;
    if (heading) {
        document.title = `${heading.textContent.trim()} · ${where} · ${PAGE_TITLE}`;
        if (moved) {
            heading.setAttribute('tabindex', '-1');
            heading.focus({ preventScroll: false });
        }
    }
}

function handleStepChange() {
    const currentStep = stepper.getCurrentStepIndex();
    const previousStep = stepper.getPreviousStepIndex();

    if (previousStep !== null) stepHandlers[previousStep]?.onExit?.();
    stepHandlers[currentStep]?.onEnter?.();
    hideError('continue');
    announceStep(previousStep !== null);
}

// Continue moves on once the step is valid.
async function handleNextStep(stepperObj) {
    const currentStep = stepperObj.getCurrentStepIndex();

    if (currentStep === STEP_UPLOAD) {
        const problem = uploadProblem();
        if (problem) {
            refreshUploadStep();
            showError(problem, 'continue');
            return;
        }
        hideError('continue');
    }

    if (currentStep === STEP_INFO && !validateStep3(true)) return;

    // An anonymous dataset names no authors, so the summary follows the info.
    if (currentStep === STEP_INFO) {
        const datasetType = document.querySelector('input[name="dataset_type"]:checked');
        if (datasetType?.value === 'anonymous') {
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

    // Changed from the review: back to it, without the steps between.
    if (reviewing) {
        stepperObj.goTo(STEP_SUMMARY);
        return;
    }

    stepperObj.goNext();
}

// A Change button of the review opens its step, whose Continue then reads
// "Back to review".
function changeFromReview(event) {
    const button = event.target.closest('[data-review-step]');
    if (!button) return;
    reviewing = true;
    stepper.goTo(Number(button.dataset.reviewStep));
    continueButton.textContent = 'Back to review';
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

    if (stepper && stepper.getCurrentStepIndex() === STEP_UPLOAD && uploadsReady()) {
        hideError('continue');
    }
}

// Why the upload step cannot go on yet, in words, or null when it can.
function uploadProblem() {
    const state = uploadState();
    const form = document.getElementById('stepper_upload_dataset');
    const noun = (form && form.dataset.filesNoun) || 'files';
    if (state.count === 0) return `Add one of your ${noun} at least: drop it on the zone, or attach it.`;
    if (state.pending) return 'Wait until every file has finished uploading.';
    if (state.errors) return 'Remove the files that could not be uploaded, or upload them again.';
    return null;
}

export function initializeStepper() {
    const root = document.getElementById('stepper_upload_dataset');
    if (!root) return;

    stepper = new Stepper(root);
    continueButton = stepper.buttons.next;
    continueLabel = continueButton.textContent.trim();
    document.getElementById('summary')?.addEventListener('click', changeFromReview);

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
    const isAnonymousUpload = datasetTypeElement?.value === 'anonymous';
    const datasetType = datasetTypeElement
        ? document.querySelector(`label[for="${datasetTypeElement.id}"] .dataset-type-label`)?.textContent.trim() || ''
        : '';

    const publicationTypeElement = document.querySelector('select[name="publication_type"]');
    const publicationType = publicationTypeElement?.value
        ? publicationTypeElement.options[publicationTypeElement.selectedIndex]?.text.trim() || ''
        : '';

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
            name: values.name.trim(),
            affiliation: values.affiliation.trim(),
            orcid: normalizeOrcid(values.orcid),
        };
    });

    // The files staged for the dataset, on the upload page; the edit page
    // has no upload step, so no block of them.
    const registry = uploads();
    const provider = registry ? registry.provider() : null;
    const files = provider
        ? provider.files().filter((file) => file.status === 'success').map((file) => file.name)
        : [];
    const root = document.getElementById('stepper_upload_dataset');
    const noun = root?.dataset.filesNoun || 'files';

    document.getElementById('summary')?.replaceChildren(...buildSummary(document, {
        steps: {
            type: STEP_TYPE,
            files: stepper.isSkipped(STEP_UPLOAD) ? null : STEP_UPLOAD,
            info: STEP_INFO,
            authors: STEP_AUTHORS,
        },
        datasetType,
        isAnonymousUpload,
        files,
        filesNoun: noun,
        filesTitle: noun.charAt(0).toUpperCase() + noun.slice(1),
        title: document.querySelector('input[name="title"]')?.value.trim() || '',
        description: descriptionText(),
        publicationType,
        publicationDoi: document.querySelector('input[name="publication_doi"]')?.value.trim() || '',
        tags,
        license: root?.dataset.license || '',
        authors,
    }));
    drawDescription(document.querySelector('#summary .dataset-summary-description'), descriptionText());
}
