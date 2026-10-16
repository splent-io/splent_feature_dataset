import logging
import os
import tempfile
import uuid
import zipfile
from typing import List, Optional

from flask import current_app, request, url_for
from splent_framework.services.BaseService import BaseService

from splent_io.splent_feature_dataset.models import (
    DataSet,
    DSDownloadRecord,
    DSMetaData,
    DSViewRecord,
)
from splent_io.splent_feature_dataset.repositories import (
    AuthorRepository,
    DataSetRepository,
    DOIMappingRepository,
    DSDownloadRecordRepository,
    DSMetaDataRepository,
    DSViewRecordRepository,
)
from splent_io.splent_feature_dataset.signals import (
    dataset_downloaded,
    dataset_viewed,
)

logger = logging.getLogger(__name__)


def dataset_storage_dir(user_id: int, dataset_id: int) -> str:
    """Where a dataset's files live, one folder per format (uvl, glencoe…).

    The same layout uvlhub used, so its uploads folder carries over as is.
    """
    return os.path.join(
        os.getenv("WORKING_DIR", ""),
        "uploads",
        f"user_{user_id}",
        f"dataset_{dataset_id}",
    )


class DataSetService(BaseService):
    AVAILABLE_DOWNLOAD_FORMATS = ("uvl", "glencoe", "dimacs", "splot")

    def __init__(self):
        super().__init__(DataSetRepository())
        self.author_repository = AuthorRepository()
        self.dsmetadata_repository = DSMetaDataRepository()

    def paginate(self, page: int = 1, per_page: int = 5):
        return self.repository.model.query.paginate(
            page=page, per_page=per_page, error_out=False
        )

    def paginate_user_datasets(self, user_id, page: int = 1, per_page: int = 5):
        return (
            DataSet.query.filter_by(user_id=user_id)
            .order_by(DataSet.created_at.desc())
            .paginate(page=page, per_page=per_page, error_out=False)
        )

    def is_synchronized(self, dataset_id: int) -> bool:
        return self.repository.is_synchronized(dataset_id)

    """
        Synchronised dataset
    """

    def get_synchronized_datasets(self) -> List[DataSet]:
        return self.repository.get_synchronized_datasets()

    def get_synchronized_datasets_by_user(self, current_user_id: int) -> List[DataSet]:
        return self.repository.get_synchronized_datasets_by_user(current_user_id)

    def get_synchronized_dataset_by_user(
        self, current_user_id: int, dataset_id: int
    ) -> DataSet:
        return self.repository.get_synchronized_dataset_by_user(
            current_user_id, dataset_id
        )

    def count_synchronized_datasets(self) -> int:
        return self.repository.count_synchronized_datasets()

    """
        Unsynchronised dataset
    """

    def get_unsynchronized_datasets(self) -> List[DataSet]:
        return self.repository.get_unsynchronized_datasets()

    def get_unsynchronized_datasets_by_user(
        self, current_user_id: int
    ) -> List[DataSet]:
        return self.repository.get_unsynchronized_datasets_by_user(current_user_id)

    def get_unsynchronized_dataset_by_user(
        self, current_user_id: int, dataset_id: int
    ) -> DataSet:
        return self.repository.get_unsynchronized_dataset_by_user(
            current_user_id, dataset_id
        )

    def count_unsynchronized_datasets(self) -> int:
        return self.repository.count_unsynchronized_datasets()

    """
        Top X datasets...
    """

    def latest_synchronized(self) -> List[DataSet]:
        return self.repository.latest_synchronized()

    def get_top_5_datasets_by_feature_model_count(self) -> List[DataSet]:
        return self.repository.get_top_5_datasets_by_feature_model_count()

    def count_feature_models(self, dataset_id: int) -> int:
        dataset = self.repository.get_by_id(dataset_id)
        return dataset.feature_model_count

    def count_authors(self) -> int:
        return self.author_repository.count()

    def count_dsmetadata(self) -> int:
        return self.dsmetadata_repository.count()

    def get_lineage(self, dataset: DataSet) -> List[DataSet]:
        return dataset.all_versions()

    def get_uvlhub_doi(self, dataset: DataSet) -> str:
        """Public landing URL of the dataset (/doi/<doi>).

        uvlhub built it from SERVER_NAME and PREFERRED_URL_SCHEME, which also
        bound Flask's routing to that host; the request's own host serves the
        same purpose without that side effect.
        """
        doi = dataset.ds_meta_data.dataset_doi
        try:
            return url_for("dataset.subdomain_index", doi=doi, _external=True)
        except RuntimeError:  # outside a request: no host to build from
            scheme = current_app.config.get("PREFERRED_URL_SCHEME", "http")
            server = current_app.config.get("SERVER_NAME") or "localhost"
            return f"{scheme}://{server}/doi/{doi}"

    def resolve_download_formats(self, formats: Optional[List[str]]) -> List[str]:
        if formats is None:
            return list(self.AVAILABLE_DOWNLOAD_FORMATS)

        normalized_formats = [
            fmt.strip().lower() for fmt in formats if fmt and fmt.strip()
        ]
        invalid_formats = sorted(
            set(normalized_formats) - set(self.AVAILABLE_DOWNLOAD_FORMATS)
        )
        if invalid_formats:
            raise ValueError(f"Invalid format(s): {', '.join(invalid_formats)}")

        selected_formats = [
            fmt for fmt in self.AVAILABLE_DOWNLOAD_FORMATS if fmt in normalized_formats
        ]
        if not selected_formats:
            raise ValueError("No download formats selected.")

        return selected_formats

    def zip_all_datasets(self, zip_path: str):
        self.zip_all_datasets_by_formats(zip_path, self.AVAILABLE_DOWNLOAD_FORMATS)

    def zip_all_datasets_by_formats(
        self, zip_path: str, formats: Optional[List[str]] = None
    ):
        selected_formats = self.resolve_download_formats(formats)
        # uvlhub read "uploads" relative to the working directory; the storage
        # root is spelled out here so the result does not depend on it.
        uploads = os.path.join(os.getenv("WORKING_DIR", ""), "uploads")
        with zipfile.ZipFile(zip_path, "w") as zipf:
            if not os.path.isdir(uploads):
                return
            for user_dir in os.listdir(uploads):
                user_path = os.path.join(uploads, user_dir)
                if not (os.path.isdir(user_path) and user_dir.startswith("user_")):
                    continue

                for dataset_dir in os.listdir(user_path):
                    dataset_path = os.path.join(user_path, dataset_dir)
                    if not (
                        os.path.isdir(dataset_path)
                        and dataset_dir.startswith("dataset_")
                    ):
                        continue
                    try:
                        dataset_id = int(dataset_dir.split("_")[1])
                    except ValueError:
                        continue
                    if not self.is_synchronized(dataset_id):
                        continue

                    for fmt in selected_formats:
                        format_path = os.path.join(dataset_path, fmt)
                        if not os.path.isdir(format_path):
                            continue

                        for subdir, _, files in os.walk(format_path):
                            for file in files:
                                full_path = os.path.join(subdir, file)
                                relative_path = os.path.relpath(full_path, format_path)
                                zipf.write(
                                    full_path,
                                    arcname=os.path.join(
                                        dataset_dir, fmt, relative_path
                                    ),
                                )

    def zip_from_storage(self, dataset, formats: Optional[List[str]] = None):
        dataset_base_path = dataset_storage_dir(dataset.user_id, dataset.id)
        selected_formats = self.resolve_download_formats(formats)

        temp_dir = tempfile.mkdtemp()
        zip_path = os.path.join(temp_dir, f"dataset_{dataset.id}.zip")
        written_files = 0

        with zipfile.ZipFile(zip_path, "w") as zipf:
            for fmt in selected_formats:
                format_path = os.path.join(dataset_base_path, fmt)
                if not os.path.isdir(format_path):
                    continue

                for subdir, _, files in os.walk(format_path):
                    for filename in files:
                        file_path = os.path.join(subdir, filename)
                        arcname = os.path.join(
                            fmt, os.path.relpath(file_path, format_path)
                        )
                        zipf.write(file_path, arcname=arcname)
                        written_files += 1

        if written_files == 0:
            current_app.logger.warning(
                f"[ZIP] No files found for selected formats in dataset {dataset.id}"
            )
            return None

        return zip_path


class AuthorService(BaseService):
    def __init__(self):
        super().__init__(AuthorRepository())


class DSDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(DSDownloadRecordRepository())

    def the_record_exists(self, dataset: DataSet, user_cookie: str):
        return self.repository.the_record_exists(dataset, user_cookie)

    def create_new_record(self, dataset: DataSet, user_cookie: str) -> DSDownloadRecord:
        return self.repository.create_new_record(dataset, user_cookie)

    def create_cookie(self, dataset: DataSet) -> str:
        user_cookie = request.cookies.get("download_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(
            dataset=dataset, user_cookie=user_cookie
        )

        if not existing_record:
            self.create_new_record(dataset=dataset, user_cookie=user_cookie)
            # uvlhub incremented its statistics here; they listen instead.
            dataset_downloaded.send(current_app._get_current_object(), dataset=dataset)

        return user_cookie


class DSMetaDataService(BaseService):
    def __init__(self):
        super().__init__(DSMetaDataRepository())

    def update(self, id, **kwargs):
        return self.repository.update(id, **kwargs)

    def filter_by_doi(self, doi: str) -> Optional[DSMetaData]:
        return self.repository.filter_by_doi(doi)


class DSViewRecordService(BaseService):
    def __init__(self):
        super().__init__(DSViewRecordRepository())

    def the_record_exists(self, dataset: DataSet, user_cookie: str):
        return self.repository.the_record_exists(dataset, user_cookie)

    def create_new_record(self, dataset: DataSet, user_cookie: str) -> DSViewRecord:
        return self.repository.create_new_record(dataset, user_cookie)

    def create_cookie(self, dataset: DataSet) -> str:
        user_cookie = request.cookies.get("view_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing_record = self.the_record_exists(
            dataset=dataset, user_cookie=user_cookie
        )

        if not existing_record:
            self.create_new_record(dataset=dataset, user_cookie=user_cookie)
            # uvlhub incremented its statistics here; they listen instead.
            dataset_viewed.send(current_app._get_current_object(), dataset=dataset)

        return user_cookie


class DOIMappingService(BaseService):
    def __init__(self):
        super().__init__(DOIMappingRepository())

    def get_new_doi(self, old_doi: str) -> str:
        doi_mapping = self.repository.get_new_doi(old_doi)
        if doi_mapping:
            return doi_mapping.dataset_doi_new
        else:
            return None


class SizeService:
    def __init__(self):
        pass

    def get_human_readable_size(self, size: int) -> str:
        if size < 1024:
            return f"{size} bytes"
        elif size < 1024**2:
            return f"{round(size / 1024, 2)} KB"
        elif size < 1024**3:
            return f"{round(size / (1024**2), 2)} MB"
        else:
            return f"{round(size / (1024**3), 2)} GB"
