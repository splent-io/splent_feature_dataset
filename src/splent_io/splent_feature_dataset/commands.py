"""CLI commands contributed by splent_feature_dataset: the operator's side
of withdrawing a published dataset (DL-2), and of the publications that did
not end (PB-3).

Exposed under the ``feature:dataset`` group::

    splent feature:dataset withdraw 42 --reason "Requested by its authors"
    splent feature:dataset withdraw 42 --code copyright --reason "..."
    splent feature:dataset purge 42
    splent feature:dataset publication-reconcile [--dry-run]
    splent feature:dataset publication-forget 42

A published dataset is never deleted: its DOI is permanent at the
publisher. withdraw takes it down and leaves its tombstone at the DOI;
purge then takes away the files of a withdrawn one, and refuses any other.

publication-reconcile is what a product runs periodically, from cron or a
scheduler (every quarter of an hour is plenty): it completes the
publications whose record was minted without the hub learning it, lets go
of the drafts of those that stopped before, keeps the concept DOIs not yet
known, sends the metadata changes that waited, starts the publications a
reviewer approved that could not start then (publication was paused, say,
until the end of a cutover), and lists what it could not settle. It exits 1
when something is left, so a scheduler can say so.

publication-forget is for what reconcile lists on every run and cannot
settle: a failed dataset whose record its provider no longer answers for
(a draft of an account whose token the site does not hold any more). It
lets the dataset go of that record, so its owner publishes it again.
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
    from splent_io.splent_feature_dataset.editing import DatasetCommands

    dataset = _dataset_or_fail(dataset_id)
    click.echo(_describe(dataset))
    if not yes:
        click.confirm("Withdraw it? Its DOI will answer with a tombstone", abort=True)
    try:
        DatasetCommands().withdraw(dataset, reason, code=WithdrawalReason(code))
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
    from splent_io.splent_feature_dataset.editing import DatasetCommands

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
        DatasetCommands().purge(dataset)
    except DatasetMetadataValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(click.style(f"✅ Dataset {dataset_id} purged.", fg="green"))


RECONCILED = (
    ("completed", "published after all, its identifier kept now"),
    ("released", "its draft at the provider let go of, to be tried again"),
    ("concept", "its concept DOI kept"),
    ("synced", "its metadata changes sent"),
    ("started", "approved by a reviewer, its publication started"),
)


@click.command("publication-reconcile")
@click.option(
    "--dry-run",
    is_flag=True,
    help="Ask the providers and say what would change, changing nothing.",
)
def publication_reconcile(dry_run):
    """Settle the publications that did not end, and list what is left."""
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    report = PublishDataset().reconcile(dry_run=dry_run)
    for key, what in RECONCILED:
        for entry in report[key]:
            click.echo(
                f"{'would be ' if dry_run else ''}{key}: dataset {entry['dataset_id']} "
                f"({entry['provider']}, record {entry['record_id']}): {what}"
                + (f" ({entry['reason']})" if entry.get("reason") else "")
            )
    for entry in report["stuck"]:
        click.echo(
            click.style(
                f"stuck: dataset {entry['dataset_id']}, {entry['status']} "
                f"({entry['provider']}, record {entry['record_id']}): "
                f"{entry.get('reason', '')}",
                fg="yellow",
            )
        )
    settled = sum(len(report[key]) for key, _ in RECONCILED)
    click.echo(
        f"{settled} settled{' (dry run)' if dry_run else ''}, "
        f"{len(report['stuck'])} stuck."
    )
    if report["stuck"]:
        raise SystemExit(1)


@click.command("publication-forget")
@click.argument("dataset_id", type=int)
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
def publication_forget(dataset_id, yes):
    """Let a failed dataset go of a record its provider no longer answers for."""
    from splent_io.splent_feature_dataset.errors import DatasetStateError
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    dataset = _dataset_or_fail(dataset_id)
    record_id = dataset.publisher_record_id
    click.echo(_describe(dataset) + f", record {record_id} at {dataset.provider}")
    if not yes:
        click.confirm(
            "Let it go of that record? Its owner publishes it again, "
            "and a new record is opened then",
            abort=True,
        )
    try:
        reason = PublishDataset().forget(dataset)
    except DatasetStateError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(
        click.style(
            f"✅ Dataset {dataset_id} let go of record {record_id} ({reason}).",
            fg="green",
        )
    )


@click.command("dump")
def dump_command():
    """Bring the ZIP of every public dataset in step now: append what is
    missing, rebuild only after a withdrawal. A publication asks for it;
    this is for a cron, which catches any missed, and a first deploy."""
    from splent_io.splent_feature_dataset.dump import info, update_dump

    update_dump()
    built = info()
    click.echo(
        f"  {built['datasets']} datasets, {built['files']} files, "
        f"{built['size']} bytes, at {built['url']}"
        if built
        else "  no ZIP was built"
    )


cli_commands = [
    withdraw,
    purge,
    publication_reconcile,
    publication_forget,
    dump_command,
]
