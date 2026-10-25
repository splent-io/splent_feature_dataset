// My datasets (dataset/list_datasets.html): the dialogs that delete a
// dataset, retry the sync of a published one and publish a draft, which
// answer in Bootstrap toasts. What they say, in the page's language, and the
// CSRF token their posts carry come from the page, as JSON in
// #dataset-list-config. Bootstrap is the shell's (a peerDependency,
// window.bootstrap).
import { Modal, Toast } from 'bootstrap';

document.addEventListener("DOMContentLoaded", function () {
    const config = JSON.parse(document.getElementById("dataset-list-config").textContent);
    const csrfToken = config.csrfToken;
    // What the publish step says: synchronizing with a provider that keeps
    // the metadata (zenodo), publishing with any other.
    const words = config.words;

    // A Bootstrap toast in the corner. The message goes in as text: it can
    // carry a server's answer.
    function showToast(message, tone) {
        const container = document.getElementById("datasetToasts");
        if (!container) {
            window.alert(message);
            return;
        }
        const toast = document.createElement("div");
        toast.className = `toast align-items-center text-bg-${tone} border-0`;
        toast.setAttribute("role", tone === "danger" ? "alert" : "status");
        const row = document.createElement("div");
        row.className = "d-flex";
        const body = document.createElement("div");
        body.className = "toast-body";
        body.textContent = message;
        const close = document.createElement("button");
        close.type = "button";
        close.className = "btn-close btn-close-white me-2 m-auto";
        close.setAttribute("data-bs-dismiss", "toast");
        close.setAttribute("aria-label", "Close");
        row.append(body, close);
        toast.append(row);
        container.append(toast);
        toast.addEventListener("hidden.bs.toast", () => toast.remove());
        Toast.getOrCreateInstance(toast, { delay: 6000 }).show();
    }

    // An account that has to confirm its address before it publishes is
    // sent where it does (auth's answer carries the place).
    function confirmAddressFirst(data) {
        if (!data.confirm_url) return false;
        window.location.href = data.confirm_url;
        return true;
    }

    // The page lists what changed once the toast has been seen.
    function reloadSoon() {
        setTimeout(() => window.location.reload(), 1500);
    }

    // fields, when given, go as a form: the publish step's confirmation.
    async function postJson(url, fields) {
        const init = { method: "POST", headers: { "X-CSRFToken": csrfToken, "Accept": "application/json" } };
        if (fields) {
            init.body = new FormData();
            Object.entries(fields).forEach(([name, value]) => init.body.append(name, value));
        }
        const response = await fetch(url, init);
        let data = {};
        try {
            data = await response.json();
        } catch (error) {
            data = {};
        }
        return data;
    }

    function setBusy(button, label) {
        button.disabled = true;
        button.querySelector(".btn-text").textContent = label;
        const spinner = document.createElement("span");
        spinner.className = "spinner-border spinner-border-sm ms-2";
        spinner.setAttribute("aria-hidden", "true");
        button.append(spinner);
    }

    function setIdle(button, label) {
        button.disabled = false;
        button.querySelector(".btn-text").textContent = label;
        button.querySelector(".spinner-border")?.remove();
    }

    // ── Delete ──
    const deleteDatasetModal = document.getElementById("deleteDatasetModal");
    deleteDatasetModal.addEventListener("show.bs.modal", function (event) {
        const button = event.relatedTarget;
        document.getElementById("deleteDatasetTitle").textContent = `"${button.dataset.datasetTitle}"`;
        document.getElementById("deleteDatasetForm").action = button.dataset.deleteUrl;
    });

    // ── Retry the sync of a published dataset ──
    // Only a page with a dataset whose provider did not take its changes
    // holds the dialog.
    const retrySyncBtn = document.getElementById("confirmRetrySyncBtn");
    if (retrySyncBtn) {
        // What the dialog says, with the name of the dataset's provider put
        // in where the translation keeps %(provider)s.
        const retryWords = config.retryWords;
        const say = (key, provider) => retryWords[key].replace("%(provider)s", provider || "");
        let retryUrl = null;
        const alertEl = document.getElementById("retrySyncStatusAlert");
        const alertIcon = document.getElementById("retrySyncAlertIcon");
        const alertTitle = document.getElementById("retrySyncAlertTitle");
        const alertBody = document.getElementById("retrySyncAlertBody");

        function setRetrySyncAlert(state, provider) {
            const states = {
                checking: ["secondary", say("checking", provider), ""],
                available: ["success", say("available", provider), say("availableBody", provider)],
                unavailable: ["warning", say("unavailable", provider), say("unavailableBody", provider)],
            };
            const [tone, title, body] = states[state];
            alertEl.className = `alert alert-${tone} d-flex align-items-center mb-4`;
            alertIcon.className = `dataset-provider-mark dataset-provider-mark-lg me-3 text-${tone === "secondary" ? "muted" : tone}`;
            alertTitle.textContent = title;
            alertBody.textContent = body;
        }

        // The dialog in the words of the dataset's provider, and its check,
        // where the provider says it is (its health_url): any failure, a 404
        // included, reads as the provider being unavailable.
        document.addEventListener("click", function (event) {
            const button = event.target.closest(".btn-retry-sync");
            if (!button) return;
            event.preventDefault();
            retryUrl = button.dataset.retryUrl;
            const provider = button.dataset.provider;
            document.getElementById("retrySyncTitle").textContent = say("retryTitle", provider);
            document.getElementById("retrySyncBody").textContent = say("retryBody", provider);
            document.querySelectorAll("#retrySyncConfirmModal [data-provider-mark]").forEach((mark) => {
                mark.textContent = provider.charAt(0).toUpperCase();
            });
            setRetrySyncAlert("checking", provider);
            Modal.getOrCreateInstance(document.getElementById("retrySyncConfirmModal")).show();
            if (!button.dataset.healthUrl) {
                setRetrySyncAlert("unavailable", provider);
                return;
            }
            fetch(button.dataset.healthUrl)
                .then((response) => response.json())
                .then((data) => setRetrySyncAlert(data.success === true ? "available" : "unavailable", provider))
                .catch(() => setRetrySyncAlert("unavailable", provider));
        });

        retrySyncBtn.addEventListener("click", async function () {
            if (!retryUrl) return;
            setBusy(retrySyncBtn, "Syncing...");
            try {
                const data = await postJson(retryUrl);
                if (confirmAddressFirst(data)) return;
                if (data.message) {
                    Modal.getInstance(document.getElementById("retrySyncConfirmModal"))?.hide();
                    showToast(data.message, "success");
                    reloadSoon();
                } else {
                    showToast(data.error || "Failed to retry sync.", "danger");
                }
            } catch (error) {
                showToast(`Unexpected error: ${error}`, "danger");
            } finally {
                setIdle(retrySyncBtn, "Retry now");
            }
        });
    }

    // ── Publish a draft ──
    let syncUrl = null;
    const syncBtn = document.getElementById("confirmSyncBtn");

    const versionSummary = document.getElementById("syncVersionSummary");
    const declaration = document.getElementById("syncDeclaration");
    const declared = document.getElementById("syncAuthorsDeclared");
    let needsDeclaration = false;

    // What a version draft changes in the files of the version it comes
    // from, as text: its files' names are its owner's.
    function showVersionSummary(button) {
        versionSummary.replaceChildren();
        if (!button.dataset.version) {
            versionSummary.classList.add("d-none");
            return;
        }
        const changes = JSON.parse(button.dataset.versionChanges || "{}");
        const heading = document.createElement("strong");
        heading.textContent = `Version ${button.dataset.version} holds ${button.dataset.filesCount} file(s).`;
        versionSummary.append(heading);
        const list = document.createElement("ul");
        list.className = "mb-0 mt-2";
        [
            ["Kept", changes.kept],
            ["Replaced", changes.replaced],
            ["Added", changes.added],
            ["Removed", changes.removed],
        ].forEach(([label, paths]) => {
            if (!paths || paths.length === 0) return;
            const item = document.createElement("li");
            item.textContent = `${label}: ${paths.join(", ")}`;
            list.append(item);
        });
        versionSummary.append(list);
        versionSummary.classList.remove("d-none");
    }

    document.addEventListener("click", function (event) {
        const button = event.target.closest(".btn-sync");
        if (!button) return;
        event.preventDefault();
        syncUrl = button.dataset.syncUrl;
        showVersionSummary(button);
        needsDeclaration = button.dataset.needsDeclaration === "1";
        declared.checked = false;
        declaration.classList.toggle("d-none", !needsDeclaration);
        Modal.getOrCreateInstance(document.getElementById("syncConfirmModal")).show();
    });

    syncBtn.addEventListener("click", async function () {
        if (!syncUrl) return;
        if (needsDeclaration && !declared.checked) {
            showToast("Confirm that you may credit your co-authors.", "danger");
            return;
        }
        setBusy(syncBtn, words.busy);
        try {
            // Pressing the dialog's button is what confirms it (DS-4).
            const fields = { confirm: "1" };
            if (needsDeclaration) fields.authors_declared = "1";
            const provider = document.getElementById("syncProvider");
            if (provider) fields.provider = provider.value;
            const data = await postJson(syncUrl, fields);
            if (confirmAddressFirst(data)) return;
            if (data.doi || data.pid) {
                Modal.getInstance(document.getElementById("syncConfirmModal"))?.hide();
                // A DOI, or the hub's own identifier (local_publication's).
                showToast(`${words.done} ${data.doi ? "DOI" : "ID"}: ${data.doi || data.pid}`, "success");
                reloadSoon();
            } else if (data.status === "publishing" || data.status === "submitted") {
                // Still under way when the page stopped waiting, or sent
                // for review by the hub's policy (202).
                Modal.getInstance(document.getElementById("syncConfirmModal"))?.hide();
                showToast(data.message, "info");
                reloadSoon();
            } else {
                showToast(data.error || words.failed, "danger");
            }
        } catch (error) {
            showToast(`Unexpected error: ${error}`, "danger");
        } finally {
            setIdle(syncBtn, words.idle);
        }
    });
});
