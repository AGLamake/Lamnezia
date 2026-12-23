from django.apps import AppConfig


class CascadeConfig(AppConfig):
    name = "apps.cascade"

    def ready(self) -> None:
        from apps.cascade import operations, receivers  # noqa: F401, PLC0415  registers operation kinds

        receivers.connect()
