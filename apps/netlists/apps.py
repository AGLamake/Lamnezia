from django.apps import AppConfig


class NetlistsConfig(AppConfig):
    name = "apps.netlists"

    def ready(self) -> None:
        from apps.netlists import receivers  # noqa: PLC0415  the models are not ready before

        receivers.connect()
