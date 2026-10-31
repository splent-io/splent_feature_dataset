// The dataset page (dataset/view_dataset.html): the BibTeX export's dialogs.
// The description shows whole, as a repository shows its README. Bootstrap
// is the shell's (a peerDependency, window.bootstrap).
import { Modal } from 'bootstrap';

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

document.addEventListener('DOMContentLoaded', initBibtexExport);
