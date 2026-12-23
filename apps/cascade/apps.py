from django.apps import AppConfig


class CascadeConfig(AppConfig):
    name = "apps.cascade"

    def ready(self) -> None:
        from apps.cascade import operations, receivers  # noqa: F401, PLC0415  registers operation kinds
        from apps.cascade.services import exit_peers, groups, lists  # noqa: F401, PLC0415  registers their users

        receivers.connect()
