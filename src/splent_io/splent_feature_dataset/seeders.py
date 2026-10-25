from splent_framework.seeders.BaseSeeder import BaseSeeder

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DSMetaData,
    PublicationType,
)
from splent_io.splent_feature_dataset.publication import mints_dois


class DataSetSeeder(BaseSeeder):
    """Four sample datasets: metadata and authors.

    On a hub whose providers mint DOIs (zenodo, uvlhub), they are records as
    uvlhub 2.12 held them: published, each with a sample DOI (10.1234/
    datasetN) and its deposition, which a seed cannot ask Zenodo for. The
    feature of their type stores their files, and finds them by those DOIs
    (uvl: three UVL models each, with their feature models).

    On any other hub (local_publication's) they are drafts: a DOI with a
    prefix nobody registered would be a false one, and a dataset published
    with no file is no record. Their files are the type's seeder's, or the
    hub's own, and their publication too: through PublishDataset, with the
    provider the product has. Their metrics are the type's seeder's on any
    hub (DSMetrics stays empty here).
    """

    def run(self):
        # Retrieve users
        user1 = User.query.filter_by(email="user1@example.com").first()
        user2 = User.query.filter_by(email="user2@example.com").first()

        if not user1 or not user2:
            raise Exception("Users not found. Please seed users first.")

        records = mints_dois()

        # Create DSMetaData instances
        ds_meta_data_list = [
            DSMetaData(
                deposition_id=1 + i if records else None,
                title=f"Sample dataset {i + 1}",
                description=f"Description for dataset {i + 1}",
                publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
                publication_doi=(
                    f"https://www.doi.org/10.1234/dataset{i + 1}" if records else ""
                ),
                dataset_doi=f"10.1234/dataset{i + 1}" if records else None,
                tags="tag1, tag2",
            )
            for i in range(4)
        ]
        seeded_ds_meta_data = self.seed(ds_meta_data_list)

        # Create Author instances and associate with DSMetaData
        authors = [
            Author(
                name=f"Author {i + 1}",
                affiliation=f"Affiliation {i + 1}",
                orcid=f"0000-0000-0000-000{i}",
                ds_meta_data_id=seeded_ds_meta_data[i % 4].id,
            )
            for i in range(4)
        ]
        self.seed(authors)

        # Create DataSet instances. Their files come from the feature of
        # their type (uvl's seeder: three UVL models each), which counts
        # them on the dataset as they join it. Their state is the one their
        # metadata says: published with a DOI, a draft without.
        datasets = [
            DataSet(
                user_id=user1.id if i % 2 == 0 else user2.id,
                ds_meta_data_id=seeded_ds_meta_data[i].id,
            )
            for i in range(4)
        ]
        self.seed(datasets)
