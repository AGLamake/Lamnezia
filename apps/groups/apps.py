from django.apps import AppConfig


class GroupsConfig(AppConfig):
    name = "apps.groups"

    def ready(self) -> None:
        # Registers the operation kinds, the key groups and the members behind a relay.
        from apps.groups import operations, receivers  # noqa: F401, PLC0415
        from apps.groups.services import addressing, replication  # noqa: F401, PLC0415

        receivers.connect()
