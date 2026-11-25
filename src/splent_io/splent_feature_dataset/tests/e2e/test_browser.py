"""
End-to-end tests for splent_feature_dataset.

Run with:  splent feature:test splent_feature_dataset --e2e
(needs the seeded sample datasets: splent db:seed)
"""

import time

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.file_detector import LocalFileDetector
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from splent_framework.environment.host import get_host_for_selenium_testing
from splent_framework.selenium.common import close_driver, initialize_driver

# The top datasets section of the home page, whichever shell draws it.
HOME_SECTION = "section.datasets-home"


@pytest.fixture()
def browser():
    driver = initialize_driver()
    yield driver
    close_driver(driver)


#: The accept button of the framework's confirmation (splent-ui.js).
CONFIRM = "[aria-labelledby='splent-confirm-title'] .modal-footer .btn-danger"


def test_home_shows_the_sample_datasets(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/")
    section = browser.find_element(By.CSS_SELECTOR, HOME_SECTION)
    assert "Sample dataset" in section.text


def test_home_download_menu_opens_on_a_click(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/")
    menu = browser.find_element(By.CSS_SELECTOR, f"{HOME_SECTION} details")
    first_format = menu.find_element(By.CSS_SELECTOR, "input[name=formats]")
    assert not first_format.is_displayed()

    menu.find_element(By.TAG_NAME, "summary").click()

    assert first_format.is_displayed()
    form = menu.find_element(By.TAG_NAME, "form")
    assert "/datasets/download/" in form.get_attribute("action")


def _assert_the_qr_dialog_opens(browser, button):
    # No page carries the dialog: the first QR button pressed builds it.
    assert not browser.find_elements(By.ID, "datasetQrModal")

    _click(browser, button)

    dialog = WebDriverWait(browser, 10).until(
        EC.visibility_of_element_located((By.ID, "datasetQrModal"))
    )
    assert browser.execute_script("return arguments[0].open", dialog)
    image = dialog.find_element(By.ID, "datasetQrModalImage")
    dataset_id = button.get_attribute("data-dataset-id")
    assert f"/datasets/{dataset_id}/qr?format=png" in image.get_attribute("src")
    assert dialog.find_element(By.ID, "datasetQrModalUrl").text
    dialog.find_element(By.CSS_SELECTOR, ".dataset-qr-dialog-close").click()
    WebDriverWait(browser, 10).until(lambda _: not dialog.is_displayed())


def test_home_doi_pill_opens_the_qr_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/")
    button = browser.find_element(
        By.CSS_SELECTOR, f"{HOME_SECTION} .dataset-qr-trigger"
    )

    _assert_the_qr_dialog_opens(browser, button)


def test_doi_page_pill_opens_the_qr_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    button = browser.find_element(By.CSS_SELECTOR, ".dataset-doi .dataset-qr-trigger")

    _assert_the_qr_dialog_opens(browser, button)


def test_doi_page_opens_the_bibtex_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    # Below the fold in the app shell, under its footer until scrolled to.
    _click(browser, browser.find_element(By.ID, "dataset-export-bibtex"))
    WebDriverWait(browser, 10).until(
        EC.visibility_of_element_located((By.ID, "bibtexExportModal"))
    )


def test_the_download_menu_of_the_dataset_page_opens_under_its_button(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    # Download sits among the header's actions, at the right of the title.
    card = browser.find_element(By.CSS_SELECTOR, ".dataset-header-actions")
    toggle = card.find_element(By.CSS_SELECTOR, ".dropdown > .dropdown-toggle")
    menu = card.find_element(By.CSS_SELECTOR, "[data-download-menu]")

    _click(browser, toggle)

    WebDriverWait(browser, 10).until(lambda d: menu.is_displayed())
    _assert_opens_by_its_toggle(browser, toggle, menu)


# ── The upload form, My datasets and the dataset page ────────────────────────
#
# These sign in as the seeded user1, draw the upload zone of the feature that
# fills dataset.form.upload (hubfile, where the product has it), and delete what they create.

SEEDED_USER = ("user1@example.com", "1234")
NEXT = "[data-stepper-action=next]"
MODEL = "features\n    Pizza\n        optional\n            Cheese\n"
# SortableJS moves the blocks on the browser's drag events, which WebDriver's
# mouse actions do not start, so the drag is dispatched as those events.
DRAG_SECOND_AUTHOR_ABOVE_THE_FIRST = """
const [first, second] = document.querySelectorAll('#authors-container .dataset-author');
const handle = second.querySelector('.draggable-handle');
const at = (el, dy) => {
    const r = el.getBoundingClientRect();
    return { clientX: r.x + 10, clientY: r.y + dy, bubbles: true, cancelable: true, button: 0 };
};
const data = new DataTransfer();
handle.dispatchEvent(new PointerEvent('pointerdown', { ...at(handle, 5), pointerType: 'mouse', isPrimary: true }));
handle.dispatchEvent(new MouseEvent('mousedown', at(handle, 5)));
second.dispatchEvent(new DragEvent('dragstart', { ...at(handle, 5), dataTransfer: data }));
setTimeout(() => {
    for (const type of ['dragenter', 'dragover', 'dragover']) {
        first.dispatchEvent(new DragEvent(type, { ...at(first, 5), dataTransfer: data }));
    }
    setTimeout(() => {
        first.dispatchEvent(new DragEvent('drop', { ...at(first, 5), dataTransfer: data }));
        second.dispatchEvent(new DragEvent('dragend', { ...at(first, 5), dataTransfer: data }));
    }, 100);
}, 100);
"""


def _click(browser, element):
    # Instantly: Bootstrap scrolls smoothly, and a click aimed while the page
    # still moves lands on whatever is there by then.
    browser.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", element
    )
    time.sleep(0.3)
    element.click()


# Where an open menu sits against its toggle: right under it, or right over
# it where Popper flips it for want of room below, and beside it. AdminKit's
# opening animation of .dropdown-menu once beat Popper's placement, and the
# menus opened at a corner of the window or over their own button.
MENU_AGAINST_TOGGLE = """
const [t, m] = [arguments[0], arguments[1]].map(e => e.getBoundingClientRect());
return {
    below: m.top >= t.bottom - 2 && m.top <= t.bottom + 12,
    above: m.bottom <= t.top + 2 && m.bottom >= t.top - 12,
    beside: m.left < t.right && m.right > t.left,
};
"""


def _assert_opens_by_its_toggle(browser, toggle, menu):
    # Where the opening animation (a quarter of a second) leaves it.
    time.sleep(0.5)
    at = browser.execute_script(MENU_AGAINST_TOGGLE, toggle, menu)
    assert (at["below"] or at["above"]) and at["beside"], at


def _sign_in(browser, host):
    browser.get(f"{host}/login")
    browser.find_element(By.NAME, "email").send_keys(SEEDED_USER[0])
    browser.find_element(By.NAME, "password").send_keys(SEEDED_USER[1])
    browser.find_element(By.CSS_SELECTOR, "form [type=submit]").click()
    WebDriverWait(browser, 15).until(lambda d: "/login" not in d.current_url)


def _step(browser):
    return browser.execute_script(
        "return [...document.querySelectorAll('[data-stepper-element=nav]')]"
        ".findIndex(n => n.classList.contains('current')) + 1"
    )


def _uploads(browser):
    return browser.execute_script(
        "const p = window.SPLENT && SPLENT.dataset.uploads.provider();"
        "return p ? p.files() : null;"
    )


def _authors(browser):
    return browser.execute_script(
        "return [...document.querySelectorAll('#authors-container .author-name')]"
        ".map(i => i.value)"
    )


def _delete_from_my_datasets(browser, host, title):
    """Delete the draft titled ``title`` as its owner does: its row's menu,
    then the framework's confirmation (data-confirm)."""
    browser.get(f"{host}/datasets/list")
    rows = [
        r
        for r in browser.find_elements(By.CSS_SELECTOR, "#myDatasetsTable tbody tr")
        if title in r.text
    ]
    for row in rows[:1]:
        _click(
            browser,
            row.find_element(By.CSS_SELECTOR, "[aria-label^='More actions for']"),
        )
        _click(
            browser,
            row.find_element(
                By.CSS_SELECTOR, "form[action*='/dataset/delete/'] [type=submit]"
            ),
        )
        accept = WebDriverWait(browser, 10).until(
            EC.visibility_of_element_located((By.CSS_SELECTOR, CONFIRM))
        )
        _click(browser, accept)
        WebDriverWait(browser, 15).until(EC.staleness_of(row))


def test_a_draft_goes_through_every_step_with_its_authors_in_order(browser, tmp_path):
    host = get_host_for_selenium_testing()
    title = f"E2E draft {int(time.time())}"
    model = tmp_path / "e2e_pizza.uvl"
    model.write_text(MODEL)
    browser.file_detector = LocalFileDetector()
    wait = WebDriverWait(browser, 20)
    _sign_in(browser, host)

    browser.get(f"{host}/datasets/upload")
    if not browser.find_elements(
        By.CSS_SELECTOR, "[data-hubfile-upload], .dataset-upload-zone"
    ):
        pytest.skip("no feature fills dataset.form.upload in this product")
    wait.until(lambda d: _uploads(d) is not None)
    try:
        _click(browser, browser.find_element(By.CSS_SELECTOR, "label[for=draft]"))
        wait.until(lambda d: d.find_element(By.ID, "step_1_summary").text == "Draft")
        _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
        wait.until(lambda d: _step(d) == 2)
        # Continue waits for a staged file.
        assert not browser.find_element(By.CSS_SELECTOR, NEXT).is_enabled()
        browser.find_element(By.CSS_SELECTOR, "input.dz-hidden-input").send_keys(
            str(model)
        )
        wait.until(lambda d: [f["status"] for f in _uploads(d)] == ["success"])
        assert browser.find_element(By.ID, "step_2_summary").text == "1 file uploaded"
        _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
        wait.until(lambda d: _step(d) == 3)

        browser.find_element(By.ID, "dataset_title").send_keys(title)
        # The description is a textarea of Markdown (D21), no editor's frame.
        browser.find_element(By.ID, "dataset_editor").send_keys(
            "A draft the browser check uploads and deletes."
        )
        tags = browser.find_element(By.CSS_SELECTOR, ".tagify__input")
        _click(browser, tags)
        tags.send_keys("e2e", Keys.ENTER)
        wait.until(
            lambda d: '"e2e"' in d.find_element(By.ID, "tags").get_attribute("value")
        )
        _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
        wait.until(lambda d: _step(d) == 4)

        for name in ("Zoe Second", "Ana First"):
            _click(browser, browser.find_element(By.ID, "add-author-btn"))
            browser.find_elements(By.CSS_SELECTOR, "#authors-container .author-name")[
                -1
            ].send_keys(name)
        browser.execute_script(DRAG_SECOND_AUTHOR_ABOVE_THE_FIRST)
        wait.until(lambda d: _authors(d) == ["Ana First", "Zoe Second"])
        _click(browser, browser.find_element(By.CSS_SELECTOR, NEXT))
        wait.until(lambda d: _step(d) == 5)
        summary = browser.find_element(By.ID, "summary").text
        assert summary.index("Ana First") < summary.index("Zoe Second")

        _click(
            browser,
            browser.find_element(By.CSS_SELECTOR, "[data-stepper-action=submit]"),
        )
        wait.until(lambda d: "/datasets/list" in d.current_url)
        table = wait.until(EC.presence_of_element_located((By.ID, "myDatasetsTable")))
        link = [a for a in table.find_elements(By.TAG_NAME, "a") if a.text == title][0]

        browser.get(link.get_attribute("href"))
        # About, folded under the header on a narrow window: its text all
        # the same.
        meta = browser.find_element(By.CSS_SELECTOR, ".dataset-about").get_attribute(
            "textContent"
        )
        assert meta.index("Ana First") < meta.index("Zoe Second")
        assert "e2e" in meta
    finally:
        _delete_from_my_datasets(browser, host, title)


def test_my_datasets_draws_plain_tables_and_its_dialogs(browser):
    host = get_host_for_selenium_testing()
    _sign_in(browser, host)
    browser.get(f"{host}/datasets/list")

    assert not browser.execute_script(
        "return typeof window.jQuery !== 'undefined' && !!jQuery.fn.DataTable"
    )
    row = browser.find_element(
        By.CSS_SELECTOR, "#myDatasetsTable tbody tr[data-status='published']"
    )
    toggle = row.find_element(By.CSS_SELECTOR, "[aria-label^='More actions for']")
    _click(browser, toggle)
    menu = row.find_element(By.CSS_SELECTOR, ".dropdown-menu")
    WebDriverWait(browser, 10).until(lambda d: menu.is_displayed())
    _assert_opens_by_its_toggle(browser, toggle, menu)
    assert "Download (ZIP)" in menu.text
