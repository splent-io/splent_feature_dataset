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
    product without it. Every module still imports, and the storage paths
    are the ones hubfile wrote to."""
    code = (
        "import sys\n"
        "sys.modules['splent_io.splent_feature_hubfile'] = None\n"
        "import splent_io.splent_feature_dataset\n"
        "from splent_io.splent_feature_dataset import (\n"
        "    hooks, models, routes, routes_api, routes_edit, seeders, services,\n"
        "    storage,\n"
        ")\n"
        "print(storage.storage_root())\n"
        "print(services.dataset_storage_dir(7, 9))\n"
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
    assert result.stdout.split() == [
        os.path.join(str(tmp_path), "hubfile"),
        os.path.join(str(tmp_path), "hubfile", "user_7", "dataset_9"),
    ]
