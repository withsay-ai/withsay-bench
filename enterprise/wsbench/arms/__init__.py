"""The arms that are not the strong rule (design 2.5, WP6): the current process as a proxy, the product as shipped
and as proposed, and the combination with a rule the caller passes in. `wsbench.rule` is never imported."""

from __future__ import annotations

from . import combined, proxy, withsay_actions, withsay_memory

_WITHSAY = ("C_default", "C_strict", "C_hold")
_COMBINED = ("D", "D_and")


def build_action(name: str, rule=None):
    if name == "A_proxy":
        return proxy.ProxyAction()
    if name in _WITHSAY:
        return withsay_actions.WithsayAction(name, strict=name != "C_default", hold=name == "C_hold")
    if name in _COMBINED:
        return combined.CombinedAction(name, _need(name, rule), all_verified=name == "D_and")
    raise ValueError(f"no action arm {name!r} here")


def build_memory(name: str, rule=None):
    if name == "A_proxy":
        return proxy.ProxyMemory()
    if name in _WITHSAY:
        return withsay_memory.WithsayMemory(name, strict=name != "C_default", hold=name == "C_hold")
    if name in _COMBINED:
        return combined.CombinedMemory(name, _need(name, rule))
    raise ValueError(f"no memory arm {name!r} here")


def _need(name: str, rule):
    if rule is None:
        raise ValueError(f"arm {name} needs the rule arm passed in")
    return rule
