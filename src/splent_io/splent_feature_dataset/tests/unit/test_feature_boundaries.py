"""dataset sits under the features that build on it: hubfile writes its
files, explore searches it, featuremodel, zenodo and the rest add to it.
They name dataset and it names none of them. It reaches them through the
service locator and opens slots for them to fill, so a product line can
say "hubfile requires dataset" without also saying the reverse, which no
product could load.

The first two tests read the code the way product:validate reads it for
dependencies (imports, and the endpoints the templates link to). The last
one runs the feature in an interpreter where hubfile cannot be imported.
"""

import os
import re
import subprocess
import sys
import tomllib
from importlib.util import find_spec
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]

IMPORTED = re.compile(r"(?:from|import)\s+splent_io\.splent_feature_(\w+)")
LINKED = re.compile(r"(?:url_for|endpoint_exists)\s*\(\s*['\"](\w+)\.")


def _contract() -> dict:
    for folder in PACKAGE.parents:
        pyproject = folder / "pyproject.toml"
        if pyproject.is_file():
            data = tomllib.loads(pyproject.read_text())
            if data.get("project", {}).get("name") == "splent_feature_dataset":
                return data["tool"]["splent"]["contract"]
    raise AssertionError("no pyproject.toml of splent_feature_dataset above it")


def _required() -> set[str]:
    """The features requires.features names, without version specifiers."""
    return {
        re.match(r"[^\s<>=!~;,\[@]+", entry).group(0)
        for entry in _contract()["requires"]["features"]
    }


def _sources():
    for path in sorted(PACKAGE.rglob("*")):
        if path.suffix not in {".py", ".html"}:
            continue
        if "tests" in path.relative_to(PACKAGE).parts:
            continue  # a test may build a scenario with any feature
        yield path


def test_the_contract_does_not_require_hubfile():
    assert "hubfile" not in _required()


def test_the_contract_does_not_require_apikeys():
    """API v1 is dataset_api's (H7): the line says dataset_api => apikeys,
    and dataset no longer requires it. While a product has apikeys and not
    dataset_api, this feature still serves v1, for one minor."""
    assert "apikeys" not in _required()
    assert "apikeys" in _contract()["requires"]["features_optional"]


def test_the_code_names_no_feature_it_does_not_require():
    allowed = _required() | {"dataset"}
    named = []
    for path in _sources():
        pattern = IMPORTED if path.suffix == ".py" else LINKED
        for feature in pattern.findall(path.read_text()):
            if feature not in allowed:
                named.append(f"{path.relative_to(PACKAGE)} names {feature}")

    assert named == []


def test_the_feature_works_without_hubfile(tmp_path):
    """None in sys.modules makes every import of hubfile fail, as in a
    product without it. Every module still imports, and a dataset has no
    storage to keep files in: hubfile owns it (its StorageService)."""
    # routes_api is imported only where apikeys is (serves_api_v1).
    api = "routes_api, " if find_spec("splent_io.splent_feature_apikeys") else ""
    code = (
        "import sys\n"
        "sys.modules['splent_io.splent_feature_hubfile'] = None\n"
        "import splent_io.splent_feature_dataset\n"
        "from splent_io.splent_feature_dataset import (\n"
        "    api_export, authors, citation, creation, credits, downloads, editing,\n"
        f"    hooks, lineage, models, routes, {api}routes_edit, seeders,\n"
        "    services, stacked, urls,\n"
        ")\n"
        "print(stacked.storage())\n"
    )
    env = {**os.environ, "PROTECTED_UPLOADS_DIR": str(tmp_path)}

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=300,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["None"]


def test_the_models_read_no_request_and_call_no_service():
    """DL-8: a model answers what a dataset is, in a request or out of one
    (a command, a task). Its addresses are urls.py's, its sizes sizes.py's,
    and nothing of it reaches the services, the request or who is signed
    in."""
    source = (PACKAGE / "models.py").read_text()

    for forbidden in (
        "from flask import",
        "flask_login",
        "current_user",
        "splent_feature_dataset.services",
        "DataSetService",
    ):
        assert forbidden not in source, forbidden


def test_the_feature_works_without_apikeys(tmp_path):
    """None in sys.modules makes every import of apikeys fail, as in a
    product without it: every module imports, and this feature serves no
    API v1."""
    code = (
        "import sys\n"
        "sys.modules['splent_io.splent_feature_apikeys'] = None\n"
        "import splent_io.splent_feature_dataset as feature\n"
        "from splent_io.splent_feature_dataset import (\n"
        "    api_export, creation, editing, lineage, models, routes, routes_edit,\n"
        "    services,\n"
        ")\n"
        "print(feature.serves_api_v1())\n"
    )
    env = {**os.environ, "PROTECTED_UPLOADS_DIR": str(tmp_path)}

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=300,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[-1] == "False"
