from locust import HttpUser, TaskSet, task
from splent_framework.environment.host import get_host_for_locust_testing


class DatasetBehavior(TaskSet):
    @task(3)
    def home(self):
        self.client.get("/")

    @task(2)
    def doi_page(self):
        self.client.get("/doi/10.1234/dataset1/", name="/doi/[doi]/")

    @task
    def bibtex(self):
        self.client.get("/doi/10.1234/dataset1/bibtex/", name="/doi/[doi]/bibtex/")


class DatasetUser(HttpUser):
    tasks = [DatasetBehavior]
    min_wait = 5000
    max_wait = 9000
    host = get_host_for_locust_testing()
