import pytest
from langchain_core.runnables import RunnableLambda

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


def test_results_come_back_in_order_across_several_requests():
    assert run(list("abcde"), RunnableLambda(shout)) == list("ABCDE")


def test_each_request_carries_at_most_batch_size_items():
    sizes = []

    def record(request):
        sizes.append(len(request["items"]))
        return shout(request)

    run(list("abcde"), RunnableLambda(record), batch_size=2)
    assert sorted(sizes) == [1, 2, 2]


def test_no_items_means_the_chain_is_never_called():
    class Exploding:
        def batch(self, *_a, **_k):
            raise AssertionError("must not be called")

    assert run([], Exploding()) == []


def test_the_concurrency_cap_is_passed_to_the_chain():
    seen = {}

    class Recording:
        def batch(self, inputs, config=None, **_kwargs):
            seen["config"] = config
            return [[x.upper() for x in request["items"]] for request in inputs]

    run(["a"], Recording(), max_concurrency=3)
    assert seen["config"] == {"max_concurrency": 3}


def test_a_refused_batch_is_retried_one_item_at_a_time():
    result = run(["a", "bad", "c", "d", "e"], RunnableLambda(shout), batch_size=2)
    assert result == ["A", "BLOCKED:bad", "C", "D", "E"]


def test_other_errors_are_raised_not_hidden():
    def boom(_request):
        raise RuntimeError("rate limit exhausted")

    with pytest.raises(RuntimeError, match="rate limit exhausted"):
        run(["a"], RunnableLambda(boom))


def test_without_a_blocked_check_every_error_is_raised():
    with pytest.raises(Refused):
        run_in_batches(
            ["bad"],
            RunnableLambda(shout),
            make_request=lambda chunk: {"items": list(chunk)},
            from_reply=lambda chunk, reply: list(reply),
            on_blocked=lambda item: f"BLOCKED:{item}",
            batch_size=2,
            max_concurrency=2,
        )
