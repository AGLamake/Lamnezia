"""The container of the cascade agent on a server: its image, files, state and removal."""

import shlex
from collections.abc import Mapping

from django.utils.translation import gettext as _

from amnezia_core.cascade import CascadeConfig
from amnezia_core.cascade_state import CascadeState
from amnezia_core.errors import CascadeFormatError
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.services import image
from apps.cascade.services.config import CONFIG_FILE, CascadePlan
from apps.operations.services.context import OperationContext
from apps.operations.services.waiting import wait_until
from apps.protocols.services.agent_container import AgentContainer
from apps.ssh.errors import RemoteFileNotFoundError, SshError
from apps.ssh.services import RemoteHost
from apps.ssh.services.remote import ShellTarget

STATE_PATH = f"{image.FOLDER}/state.json"
# The agent looks at its config every second and retries a failure in five.
RELEASE_TIMEOUT = 20.0
RELEASE_INTERVAL = 1.0

# The sums of the config and the rule files; a pattern without files stays as it is and is skipped.
_SUMS = (
    f"cd {image.FOLDER} || exit 1\n"
    f"for file in {CONFIG_FILE} clients-*.txt networks-*.txt domains-*.txt; do\n"
    '  [ ! -f "$file" ] || sha256sum "$file" || exit 1\n'
    "done\n"
)


def read_state(shell: ShellTarget) -> CascadeState:
    """The state the agent wrote; CascadeFormatError if it is not one."""
    try:
        return CascadeState.parse(shell.read_file(STATE_PATH).decode())
    except UnicodeDecodeError as error:
        raise CascadeFormatError("The state is not UTF-8.") from error


def file_sums(shell: ShellTarget) -> dict[str, str]:
    """SHA-256 of the files the panel writes to the agent, by name."""
    lines = (line.split(maxsplit=1) for line in shell.run(_SUMS).splitlines())
    return {name: digest for digest, name in lines}


class CascadeContainer:
    """The agent container of one server; calls that change it run under the server lock."""

    def __init__(self, host: RemoteHost, ctx: OperationContext) -> None:
        self._host = host
        self._ctx = ctx
        self._docker = AgentContainer(host, ctx, image.NAME, image.FOLDER)

    @property
    def exists(self) -> bool:
        return self._docker.exists

    def build(self) -> None:
        with self._ctx.step(_("Build the image of the cascade agent")):
            self._docker.build(image.dockerfile())

    def start(self) -> None:
        """Start the container from the image in place of the old one, in a network of its own."""
        with self._ctx.step(_("Start the container of the cascade agent")):
            names = self._host.docker("network", "ls", "--format", "{{.Name}}").split()
            if image.NETWORK not in names:
                self._host.docker("network", "create", image.NETWORK)
            self._docker.replace(image.RUN_OPTIONS)

    def ensure_running(self) -> None:
        """Start a stopped container again; without one the cascade is to be installed."""
        with self._ctx.step(_("Check the container of the cascade agent")):
            if not self._docker.exists:
                raise CascadeError(CascadeErrorCode.NOT_INSTALLED, "no container")
            if not self._docker.running:
                self._docker.start_again()

    def write(self, plan: CascadePlan) -> None:
        """Write the files of the plan and the agent. The rule files go first: the agent takes a
        config once every rule has its files; the ones no rule needs go last."""
        with self._ctx.step(_("Write the settings of the cascade")):
            self._write_files(plan.rule_files)
            self._write_files({CONFIG_FILE: plan.files[CONFIG_FILE]})
            stale = sorted(file_sums(self._docker.shell).keys() - plan.files.keys())
            if stale:
                paths = shlex.join(f"{image.FOLDER}/{name}" for name in stale)
                self._docker.shell.run(f"rm -f -- {paths}")
        with self._ctx.step(_("Write the cascade agent")):
            self._docker.put_agent(image.agent_source())

    def release(self) -> bool:
        """Let the agent give the containers their own way out back; False if it did not."""
        with self._ctx.step(_("Detach the containers from the cascade")):
            try:
                if not self._docker.exists:
                    self._ctx.log(_("The container of the agent is not on the server."))
                    return False
                if not self._docker.running:
                    self._docker.start_again()
                self._write_files({CONFIG_FILE: CascadeConfig(()).to_json().encode()})
                released = wait_until(
                    self._is_released, timeout=RELEASE_TIMEOUT, interval=RELEASE_INTERVAL
                )
            except SshError as error:
                self._ctx.log(error.message)
                return False
            if not released:
                self._ctx.log(_("The agent did not answer in time."))
            return released

    def remove(self) -> None:
        """Drop the container with its image, files and network."""
        with self._ctx.step(_("Remove the container of the cascade agent")):
            self._docker.remove_all()
            if self._docker.exists:
                raise CascadeError(CascadeErrorCode.NOT_REMOVED, image.NAME)
            self._host.sh(shlex.join(["docker", "network", "rm", image.NETWORK]))

    def _is_released(self) -> bool:
        try:
            state = read_state(self._docker.shell)
        except (RemoteFileNotFoundError, CascadeFormatError):
            return False
        return not state.entries and not state.error

    def _write_files(self, files: Mapping[str, bytes]) -> None:
        for name, content in files.items():
            self._docker.shell.write_file_atomic(f"{image.FOLDER}/{name}", content, mode=0o600)
