// The summary step of the upload and edit forms, what the dataset is about to
// be saved with. Its values are what the reader typed, or on the edit page
// what the dataset holds, which the account it came from may have written
// (an ownership transfer hands a dataset over as it is). So every value goes
// in as text, through elements built here, and never as markup.

function element(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

// <p><strong>Label:</strong> value</p>
function labelled(doc, label, value) {
    const line = doc.createElement('p');
    line.append(element(doc, 'strong', `${label}:`), ` ${value}`);
    return line;
}

// The nodes of the summary, in order, for summaryDiv.replaceChildren().
export function buildSummary(doc, summary) {
    const nodes = [element(doc, 'h3', 'Summary')];

    const type = doc.createElement('p');
    type.append(element(doc, 'strong', 'Dataset Type:'), doc.createElement('br'), summary.datasetType);
    nodes.push(type);

    if (summary.isAnonymousUpload) {
        const notice = element(doc, 'div', undefined, 'alert alert-warning py-3');
        notice.append(element(doc, 'strong', 'Anonymous upload:'), ' enabled.');
        nodes.push(notice);
    }

    // The description goes in as text too. The stepper then draws it as the
    // dataset page will, from the server's preview (editor.drawDescription),
    // into its .dataset-summary-description.
    const description = doc.createElement('div');
    description.className = 'mb-3';
    description.append(
        element(doc, 'strong', 'Description:'),
        element(doc, 'div', summary.description, 'dataset-summary-description dataset-description-body mt-1'),
    );

    nodes.push(
        labelled(doc, 'Title', summary.title),
        description,
        labelled(doc, 'Publication Type', summary.publicationType),
        labelled(doc, 'Publication DOI', summary.publicationDoi),
    );

    const tags = doc.createElement('p');
    tags.append(element(doc, 'strong', 'Tags:'), ' ');
    if (summary.tags.length > 0) {
        summary.tags.forEach((tag) => tags.append(element(doc, 'span', tag, 'badge bg-primary me-1')));
    } else {
        tags.append('No tags provided');
    }
    nodes.push(tags, element(doc, 'h4', 'Authors'));

    if (summary.isAnonymousUpload) {
        const anonymous = doc.createElement('p');
        anonymous.append(
            element(doc, 'strong', 'Anonymous:'),
            ' Enabled. Author details will be hidden in publication.',
        );
        nodes.push(anonymous);
    } else if (summary.authors.length > 0) {
        const list = doc.createElement('ul');
        summary.authors.forEach((author, index) => {
            const details = doc.createElement('ul');
            details.append(
                labelledItem(doc, 'Name', author.name),
                labelledItem(doc, 'Affiliation', author.affiliation),
                labelledItem(doc, 'ORCID', author.orcid),
            );
            const item = doc.createElement('li');
            item.append(element(doc, 'strong', `Author ${index + 1}:`), details);
            list.append(item);
        });
        nodes.push(list);
    } else {
        nodes.push(element(doc, 'p', 'No authors added.'));
    }

    return nodes;
}

// <li><strong>Label:</strong> value</li>
function labelledItem(doc, label, value) {
    const item = doc.createElement('li');
    item.append(element(doc, 'strong', `${label}:`), ` ${value}`);
    return item;
}
