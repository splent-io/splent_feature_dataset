"""
End-to-end tests for splent_feature_dataset.

Run with:  splent feature:test splent_feature_dataset --e2e
(needs the seeded sample datasets: splent db:seed)
"""

import pytest
from selenium.webdriver.common.by import By
from splent_framework.environment.host import get_host_for_selenium_testing
from splent_framework.selenium.common import close_driver, initialize_driver

# The top datasets section of the home page, whichever shell draws it.
HOME_SECTION = "section.datasets-home"


@pytest.fixture()
def browser():
    driver = initialize_driver()
    yield driver
    close_driver(driver)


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


def test_home_doi_pill_opens_the_qr_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/")
    dialog = browser.find_element(By.ID, "datasetQrModal")
    assert not dialog.is_displayed()

    browser.find_element(By.CSS_SELECTOR, f"{HOME_SECTION} .dataset-qr-trigger").click()

    assert browser.execute_script("return arguments[0].open", dialog)
    assert dialog.is_displayed()


def test_doi_page_opens_the_bibtex_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    browser.find_element(By.ID, "dataset-export-bibtex").click()
    assert browser.find_element(By.ID, "bibtexExportModal").is_displayed()
