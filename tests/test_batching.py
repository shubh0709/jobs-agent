
from agent.batching import run_in_batches


class Refused(Exception):
    """Stands in for a provider's content-filter rejection."""


def is_refused(error):
    return isinstance(error, Refused)


def shout(request):
    """A model that upper-cases every item in the request, rejecting the word 'bad'."""
    if "bad" in request["items"]:
        raise Refused("rejected")
    return [item.upper() for item in request["items"]]


def run(items, chain, **kwargs):
    return run_in_batches(
        items,
        chain,
        make_request=lambda chunk: {"items": list(chunk)},
        from_reply=lambda chunk, reply: list(reply),
        on_blocked=lambda item: f"BLOCKED:{item}",
        **{"batch_size": 2, "max_concurrency": 2, "is_blocked": is_refused, **kwargs},
    )














