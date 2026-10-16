"""
End-to-end tests for splent_feature_dataset.

Run with:  splent feature:test splent_feature_dataset --e2e
(needs the seeded sample datasets: splent db:seed)
"""

import pytest
from selenium.webdriver.common.by import By
from splent_framework.environment.host import get_host_for_selenium_testing
from splent_framework.selenium.common import close_driver, initialize_driver


@pytest.fixture()
def browser():
    driver = initialize_driver()
    yield driver
    close_driver(driver)


def test_home_shows_the_sample_datasets(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/")
    real = browser.find_element(By.ID, "main-datasets-real")
    assert "Sample dataset" in real.text


def test_doi_page_opens_the_bibtex_dialog(browser):
    host = get_host_for_selenium_testing()
    browser.get(f"{host}/doi/10.1234/dataset1/")
    browser.find_element(By.ID, "dataset-export-bibtex").click()
    assert browser.find_element(By.ID, "bibtexExportModal").is_displayed()
