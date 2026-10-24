from splent_framework.seeders.BaseSeeder import BaseSeeder

from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_dataset.models import (
    Author,
    DataSet,
    DSMetaData,
    DSMetrics,
    PublicationType,
)


class DataSetSeeder(BaseSeeder):
    """Four sample datasets: metadata, authors and DOIs.

    Their files are seeded by the feature of their type, which owns them
    (uvl: three UVL models per dataset, with their feature models).
    """

    def run(self):
        # Retrieve users
        user1 = User.query.filter_by(email="user1@example.com").first()
        user2 = User.query.filter_by(email="user2@example.com").first()

        if not user1 or not user2:
            raise Exception("Users not found. Please seed users first.")

        # Create DSMetrics instance
        ds_metrics = DSMetrics(number_of_models=5, number_of_features=50)
        seeded_ds_metrics = self.seed([ds_metrics])[0]

        # Create DSMetaData instances
        ds_meta_data_list = [
            DSMetaData(
                deposition_id=1 + i,
                title=f"Sample dataset {i + 1}",
                description=f"Description for dataset {i + 1}",
                publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
                publication_doi=f"https://www.doi.org/10.1234/dataset{i + 1}",
                dataset_doi=f"10.1234/dataset{i + 1}",
                tags="tag1, tag2",
                ds_metrics_id=seeded_ds_metrics.id,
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
        # them on the dataset as they join it.
        datasets = [
            DataSet(
                user_id=user1.id if i % 2 == 0 else user2.id,
                ds_meta_data_id=seeded_ds_meta_data[i].id,
            )
            for i in range(4)
        ]
        self.seed(datasets)
