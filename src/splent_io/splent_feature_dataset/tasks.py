"""The background work of the dataset feature, on the framework's task
executor (TASKS_MODE: in the request under the testing configuration, in a
thread of the web process, or in an RQ worker)."""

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
