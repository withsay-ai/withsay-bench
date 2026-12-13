"""Store faults: a write that lands and then raises, a call that times out, a scan that is cut."""

import asyncio

from langgraph.store.base import BaseStore, GetOp, ListNamespacesOp, PutOp, SearchOp


class StoreFault(RuntimeError):
    pass


def _name(op) -> str:
    if isinstance(op, PutOp):
        return "delete" if op.value is None else "put"
    return {GetOp: "get", SearchOp: "search", ListNamespacesOp: "list_namespaces"}[type(op)]


class FlakyStore(BaseStore):
    """Wraps a store. `fail_after_write=n`: the n-th write lands and then raises, once. `timeout_on`: the
    operation names that time out. `truncate_to`: the most items a search returns."""

    def __init__(self, store: BaseStore, *, fail_after_write: int | None = None, timeout_on: set[str] = frozenset(),
                 truncate_to: int | None = None) -> None:  # fmt: skip
        self.store, self.fail_after_write = store, fail_after_write
        self.timeout_on, self.truncate_to = set(timeout_on), truncate_to
        self.writes = 0

    def batch(self, ops):
        ops = list(ops)
        if slow := {_name(op) for op in ops} & self.timeout_on:
            raise TimeoutError(f"store {sorted(slow)[0]} timed out")
        results = self.store.batch(ops)
        if self.truncate_to is not None:
            results = [r[: self.truncate_to] if isinstance(op, SearchOp) else r for op, r in zip(ops, results)]
        before = self.writes
        self.writes += sum(isinstance(op, PutOp) for op in ops)
        if self.fail_after_write is not None and before < self.fail_after_write <= self.writes:
            raise StoreFault("the write landed; the reply was lost")
        return results

    async def abatch(self, ops):
        return await asyncio.to_thread(self.batch, ops)
