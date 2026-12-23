from django.apps import AppConfig


class CascadeConfig(AppConfig):
    name = "apps.cascade"

    def ready(self) -> None:
        from apps.cascade import operations, receivers  # noqa: F401, PLC0415  registers operation kinds
        from apps.cascade.services import lists  # noqa: F401, PLC0415  registers the user of lists

        receivers.connect()
