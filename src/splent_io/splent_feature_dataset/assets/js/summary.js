// The nav of the first step says which kind of dataset is chosen.
export function initializeSummary() {
    const datasetRadios = document.querySelectorAll('input[name="dataset_type"]');
    const summaryDiv = document.getElementById('step_1_summary');
    if (!summaryDiv) return;

    datasetRadios.forEach(radio => {
        radio.addEventListener('change', () => {
            const label = document.querySelector(`label[for="${radio.id}"] .dataset-type-label`);
            if (label) summaryDiv.textContent = label.textContent.trim();
        });
    });

    // Fire the initial event so the default selected value is displayed.
    document.querySelector('input[name="dataset_type"]:checked')?.dispatchEvent(new Event('change'));
}
