"""The three ways a step can go wrong. The runner treats them differently.

Error messages must never contain PHI (patient names, letter text):
use step IDs and target labels only.
"""


class NeedsReview(Exception):
    """Unsafe or unsure (identity mismatch, verify failed, unknown popup...).

    Stop at once and hand the job to a human. Never retried.
    """


class TransientError(Exception):
    """Probably temporary (slow UI, element not visible yet).

    The runner may retry the step, unless the step writes data.
    """


class FlowError(Exception):
    """The flow file or the job is invalid. A config bug, not a KIS problem."""
