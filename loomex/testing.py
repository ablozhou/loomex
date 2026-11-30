from collections import deque
from copy import deepcopy

from .errors import LoomexError
from .runtime import Runtime


class ReplayModel:
    """Replay ordered model results and capture the actual model inputs."""

    def __init__(self, replies):
        self.pending = deque(replies)
        self.requests = []

    async def __call__(self, request):
        self.requests.append(deepcopy(request))
        if not self.pending:
            raise LoomexError("replay_mismatch", "No recorded reply available")
        item = self.pending.popleft()
        if (item["agent"], item["step"]) != (request["agent"], request["step"]):
            raise LoomexError("replay_mismatch", f"Unexpected request: {request['agent']}/{request['step']}")
        return deepcopy(item["result"])

    def assert_complete(self):
        if self.pending:
            raise LoomexError("replay_mismatch", f"{len(self.pending)} unused replies")


def mock_flow(project, replies, **options):
    """Build a local runtime with an inspectable replay model."""
    return Runtime(project, ReplayModel(replies), **options)
