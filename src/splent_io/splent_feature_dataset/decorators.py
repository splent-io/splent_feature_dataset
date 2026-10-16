from flask_login import current_user
from splent_framework.decorators.decorators import pass_or_abort

from splent_io.splent_feature_dataset.services import DataSetService


def is_dataset_owner(f):
    def condition(**kwargs):
        dataset_id = kwargs.get("dataset_id")
        dataset = DataSetService().get_or_404(dataset_id)
        return dataset.user_id == current_user.id

    return pass_or_abort(condition)(f)
