"""CLI commands contributed by splent_feature_dataset: the operator's side
of withdrawing a published dataset (DL-2).

Exposed under the ``feature:dataset`` group::

    splent feature:dataset withdraw 42 --reason "Requested by its authors"
    splent feature:dataset withdraw 42 --code copyright --reason "..."
    splent feature:dataset purge 42

A published dataset is never deleted: its DOI is permanent at the
publisher. withdraw takes it down and leaves its tombstone at the DOI;
purge then takes away the files of a withdrawn one, and refuses any other.
"""

import click

from splent_io.splent_feature_dataset.errors import DatasetMetadataValidationError
from splent_io.splent_feature_dataset.models import WithdrawalReason


def _dataset_or_fail(dataset_id):
    from splent_io.splent_feature_dataset.services import DataSetService

    dataset = DataSetService().get_by_id(dataset_id)
    if dataset is None:
        raise click.ClickException(f"There is no dataset {dataset_id}.")
    return dataset


def _describe(dataset) -> str:
    meta = dataset.ds_meta_data
    return (
        f'Dataset {dataset.id}, "{meta.title}", DOI {meta.dataset_doi or "none"}, '
        f"owned by account {dataset.user_id}, {dataset.status}"
    )


@click.command("withdraw")
@click.argument("dataset_id", type=int)
@click.option(
    "--reason",
    required=True,
    help="Why it is withdrawn, as its tombstone shows it.",
)
@click.option(
    "--code",
    type=click.Choice([r.value for r in WithdrawalReason]),
    default=WithdrawalReason.OTHER.value,
    show_default=True,
    help="The kind of reason. copyright and personal_data answer 451.",
)
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def withdraw(dataset_id, reason, code, yes):
    """Withdraw a published dataset: its DOI answers with a tombstone."""
    from splent_io.splent_feature_dataset.services import DataSetService

    dataset = _dataset_or_fail(dataset_id)
    click.echo(_describe(dataset))
    if not yes:
        click.confirm("Withdraw it? Its DOI will answer with a tombstone", abort=True)
    try:
        DataSetService().withdraw(dataset, reason, code=WithdrawalReason(code))
    except DatasetMetadataValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    status = 451 if dataset.is_legally_withdrawn() else 410
    click.echo(
        click.style(
            f"✅ Dataset {dataset_id} withdrawn ({status} at its DOI).", fg="green"
        )
    )


@click.command("purge")
@click.argument("dataset_id", type=int)
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def purge(dataset_id, yes):
    """Take away the files of a withdrawn dataset, keeping its tombstone."""
    from splent_io.splent_feature_dataset.services import DataSetService

    dataset = _dataset_or_fail(dataset_id)
    click.echo(_describe(dataset))
    if not dataset.is_withdrawn():
        raise click.ClickException(
            f"Dataset {dataset_id} is not withdrawn: only a withdrawn dataset "
            "is purged. Withdraw it first."
        )
    if not yes:
        click.confirm(
            "Purge it? Its files go to the trash, and its tombstone stays",
            abort=True,
        )
    try:
        DataSetService().purge(dataset)
    except DatasetMetadataValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(click.style(f"✅ Dataset {dataset_id} purged.", fg="green"))


cli_commands = [withdraw, purge]
