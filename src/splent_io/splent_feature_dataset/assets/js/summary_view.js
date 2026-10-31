// The review step of the upload and edit forms: what the dataset is about to
// be saved with, one block per step, each with a Change button that goes
// back to its step (the stepper listens to [data-review-step]). Its values
// are what the reader typed, or on the edit page what the dataset holds,
// which the account it came from may have written (an ownership transfer
// hands a dataset over as it is). So every value goes in as text, through
// elements built here, and never as markup. The description goes in as text
// too, and the stepper then draws it as the dataset page will, from the
// server's preview (editor.drawDescription), into .dataset-summary-description.

function element(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
}

// A block of the review: its heading, its Change button and its rows.
function block(doc, title, step, rows) {
    const section = element(doc, 'section', undefined, 'dataset-review-block');
    const header = element(doc, 'div', undefined, 'dataset-review-header');
    header.append(element(doc, 'h3', title, 'dataset-review-title'));
    if (step) {
        const change = element(doc, 'button', 'Change', 'btn btn-link btn-sm dataset-review-change');
        change.type = 'button';
        change.dataset.reviewStep = String(step);
        change.append(element(doc, 'span', ` ${title.toLowerCase()}`, 'visually-hidden'));
        header.append(change);
    }
    const list = element(doc, 'dl', undefined, 'dataset-review-rows');
    rows.forEach(([label, value]) => {
        const row = element(doc, 'div', undefined, 'dataset-review-row');
        const term = element(doc, 'dt', label);
        const detail = element(doc, 'dd');
        if (typeof value === 'string') detail.textContent = value;
        else detail.append(value);
        row.append(term, detail);
        list.append(row);
    });
    section.append(header, list);
    return section;
}

// A value the reader left empty, said in muted words.
function none(doc, text) {
    return element(doc, 'span', text, 'text-body-secondary');
}

const DOI = /^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)?(10\.\d{4,9}\/\S+)$/i;

// A publication DOI as a link to doi.org, an address as a link, anything
// else as text: the server refuses it on saving.
function doiValue(doc, value) {
    if (!value) return none(doc, 'None');
    const match = DOI.exec(value.trim());
    const href = match ? `https://doi.org/${match[1]}` : value.trim();
    if (!/^https?:\/\//i.test(href)) return element(doc, 'span', value);
    const link = element(doc, 'a', match ? href : value.trim());
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener';
    return link;
}

function tagsValue(doc, tags) {
    if (!tags.length) return none(doc, 'None');
    const list = element(doc, 'span', undefined, 'd-inline-flex flex-wrap gap-1');
    tags.forEach((tag) => list.append(element(doc, 'span', tag, 'badge text-bg-light border')));
    return list;
}

function filesValue(doc, files, noun) {
    const wrapper = element(doc, 'div');
    wrapper.append(element(doc, 'div', `${files.length} ${noun}`, 'fw-semibold'));
    if (files.length) {
        const list = element(doc, 'ul', undefined, 'dataset-review-files');
        files.slice(0, 8).forEach((name) => list.append(element(doc, 'li', name)));
        if (files.length > 8) list.append(element(doc, 'li', `and ${files.length - 8} more`, 'text-body-secondary'));
        wrapper.append(list);
    }
    return wrapper;
}

function authorsValue(doc, authors) {
    if (!authors.length) return none(doc, 'No authors added');
    const list = element(doc, 'ol', undefined, 'dataset-review-authors');
    authors.forEach((author) => {
        const item = element(doc, 'li');
        item.append(element(doc, 'span', author.name, 'fw-semibold'));
        if (author.affiliation) item.append(element(doc, 'span', author.affiliation, 'text-body-secondary'));
        if (author.orcid) {
            // ORCID's iD, a brand icon the icons feature draws (data-icon),
            // before the iD in the colour of a link.
            const orcid = element(doc, 'a', undefined, 'dataset-review-orcid');
            const mark = element(doc, 'i', undefined, 'orcid-icon me-1');
            mark.dataset.icon = 'brands:orcid';
            mark.setAttribute('aria-hidden', 'true');
            orcid.append(mark, author.orcid);
            orcid.href = `https://orcid.org/${author.orcid}`;
            orcid.target = '_blank';
            orcid.rel = 'noopener';
            orcid.setAttribute('aria-label', `ORCID ${author.orcid}`);
            item.append(orcid);
        }
        list.append(item);
    });
    return list;
}

// The nodes of the review, in order, for summaryDiv.replaceChildren().
// summary.steps names the step of each block (files is null on the edit
// page, which has no upload step).
export function buildSummary(doc, summary) {
    const steps = summary.steps || {};
    const nodes = [];

    const type = element(doc, 'div');
    type.append(element(doc, 'div', summary.datasetType));
    if (summary.isAnonymousUpload) {
        type.append(element(
            doc, 'div',
            'Anonymous. The dataset names nobody until you name its authors.',
            'small text-body-secondary mt-1',
        ));
    }
    nodes.push(block(doc, 'Visibility', steps.type, [['Kind', type]]));

    if (steps.files) {
        nodes.push(block(doc, summary.filesTitle || 'Files', steps.files, [
            ['Uploaded', filesValue(doc, summary.files || [], summary.filesNoun || 'files')],
        ]));
    }

    const description = element(doc, 'div', summary.description, 'dataset-summary-description dataset-description-body');
    const information = [
        ['Title', summary.title],
        ['Description', description],
        ['Publication type', summary.publicationType || none(doc, 'Not selected')],
        ['Publication DOI', doiValue(doc, summary.publicationDoi)],
        ['Tags', tagsValue(doc, summary.tags || [])],
    ];
    if (summary.license) information.push(['License', summary.license]);
    nodes.push(block(doc, 'Information', steps.info, information));

    if (!summary.isAnonymousUpload) {
        nodes.push(block(doc, 'Authors', steps.authors, [['In order', authorsValue(doc, summary.authors || [])]]));
    }

    return nodes;
}
