// The dataset page (dataset/view_dataset.html): the toggle of a long
// description and the BibTeX export's dialogs. Bootstrap is the shell's (a
// peerDependency, window.bootstrap).
import { Modal } from 'bootstrap';

// ---------- Description toggle ----------
function initDescriptionToggle() {
    const block = document.querySelector('.dataset-description');
    if (!block) return;
    const toggle = block.querySelector('.dataset-description-toggle');
    if (!toggle) return;
    // Hide toggle if content isn't actually clipped
    requestAnimationFrame(() => {
        const body = block.querySelector('.dataset-description-body');
        if (body.scrollHeight <= body.clientHeight + 2) {
            toggle.classList.add('d-none');
            block.setAttribute('data-description-collapsed', 'false');
        }
    });
    toggle.addEventListener('click', () => {
        const collapsed = block.getAttribute('data-description-collapsed') === 'true';
        block.setAttribute('data-description-collapsed', collapsed ? 'false' : 'true');
        toggle.textContent = collapsed ? 'Show less' : 'Show more';
    });
}

// ---------- BibTeX export ----------
function initBibtexExport() {
    const bibtexBtn = document.getElementById('dataset-export-bibtex');
    if (!bibtexBtn) return;

    const viewUrl = bibtexBtn.dataset.bibtexViewUrl;
    const downloadUrl = bibtexBtn.dataset.bibtexDownloadUrl;

    bibtexBtn.addEventListener('click', () => {
        const modal = new Modal(document.getElementById('bibtexExportModal'));
        modal.show();

        document.getElementById('bibtexExportViewOption').onclick = () => {
            fetch(viewUrl)
                .then(r => r.json())
                .then(data => {
                    modal.hide();
                    const viewModal = new Modal(document.getElementById('bibtexViewModal'));
                    document.getElementById('bibtexCodeBlock').querySelector('code').textContent = '\n' + data.content;
                    viewModal.show();
                })
                .catch(err => {
                    console.error('Error fetching BibTeX content:', err);
                    modal.hide();
                    const viewModal = new Modal(document.getElementById('bibtexViewModal'));
                    document.getElementById('bibtexCodeBlock').querySelector('code').textContent =
                        document.getElementById('bibtexViewModal').dataset.failed || 'The BibTeX could not be loaded.';
                    viewModal.show();
                });
        };

        document.getElementById('bibtexExportDownloadOption').onclick = () => {
            window.location.href = downloadUrl;
            modal.hide();
        };
    });
}

document.addEventListener('DOMContentLoaded', () => {
    initDescriptionToggle();
    initBibtexExport();
});
