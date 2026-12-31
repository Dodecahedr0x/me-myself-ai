"""Preparation failures the engine tells apart."""

class WorkerError(RuntimeError):
    """A preparation failure suitable for display and retry."""

    output = ""  # the end of what the CLI itself printed, for the ticket log


class WorkerStopped(WorkerError):
    """The app is quitting, so the run was cut short. The task resumes on the next start."""


class CheckoutTimeout(WorkerError):
    """Git did not complete a local checkout operation before its deadline."""


class AgentTimeout(WorkerError):
    """A local inference process exceeded its preparation deadline."""


class CommandBudgetSpent(WorkerError):
    """A task agent asked to run something after its wrap-up turn. Carries the results it already has."""

    def __init__(self, message, results):
        super().__init__(message)
        self.results = results
