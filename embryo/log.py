"""Minimal leveled logging for the Embryo engine.

The v1 engine printed unconditionally and swallowed failures with bare
``except: pass``.  This gives us the opposite defaults: chatter is opt-in via a
``Debug`` parameter on the owner COMP, but anything that actually went wrong is
always reported, once, with enough context to act on.
"""

from __future__ import annotations


class Log:
    """Per-engine logger.

    ``info`` is gated by :attr:`enabled`; ``warn`` and ``error`` always print,
    because a silent failure in a generative system just looks like bad art.
    """

    __slots__ = ('enabled', 'muted', 'prefix', '_warned')

    def __init__(self, enabled: bool = True, prefix: str = 'Embryo'):
        self.enabled = enabled
        #: Set by batch operations (Variants, Evolve, RankSeeds) around their
        #: inner builds. Separate from `enabled`, which every build re-reads
        #: from the Debug parameter and would otherwise switch back on.
        self.muted = False
        self.prefix = prefix
        # Warnings are deduplicated so a pool problem affecting 40 nodes does
        # not produce 40 identical lines in the textport.
        self._warned: set[str] = set()

    def info(self, message: str) -> None:
        if self.enabled and not self.muted:
            print(f'{self.prefix}: {message}')

    def warn(self, message: str, *, once: bool = False) -> None:
        if once:
            if message in self._warned:
                return
            self._warned.add(message)
        print(f'{self.prefix} WARNING: {message}')

    def error(self, message: str, exc: BaseException | None = None) -> None:
        if exc is not None:
            print(f'{self.prefix} ERROR: {message} -- {type(exc).__name__}: {exc}')
        else:
            print(f'{self.prefix} ERROR: {message}')

    def reset(self) -> None:
        """Forget deduplicated warnings so the next build reports afresh."""
        self._warned.clear()
