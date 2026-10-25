"""The background work of the dataset feature, on the framework's task
executor (TASKS_MODE: in the request under the testing configuration, in a
thread of the web process, or in an RQ worker): publishing a dataset, and
asking orcid.org about the ORCID iDs it credits."""

from splent_framework.tasks import task


@task(timeout=1800)
def publish_dataset(dataset_id):
    """Publish the dataset ``dataset_id``, which a request claimed
    (publishing.PublishDataset.request).

    Never retried by the executor: a second attempt of a publish that
    stopped half way could mint a second record. The next request, or the
    reconciliation, asks the provider first, and goes on from there. The
    timeout only bounds an RQ worker's attempt; a run it stops is left
    publishing, which the reconciliation settles.
    """
    from splent_io.splent_feature_dataset.publishing import PublishDataset

    PublishDataset().run(dataset_id)


@task(timeout=60)
def check_orcid(orcid):
    """Ask orcid.org whether it knows ``orcid``, and keep its answer
    (authors.check_later, DL-5). Run once the credit is committed; an
    answer orcid.org cannot give is asked again the next time the iD is
    credited, never in a loop."""
    from splent_io.splent_feature_dataset.authors import record_check

    record_check(orcid)
