"""Process-wide, non-waiting exclusion between plugin HTTP requests and moves.

This does not cover plugin background workers. Recovery blocks deny new request
leases, but allow exclusive recovery work; the move service must check pending
recovery before accepting a new move.
"""
from contextlib import contextmanager
import threading
import logging
import time

logger = logging.getLogger(__name__)

from .registry import PluginError


class MoveGuard:
    def __init__(self):
        self._condition = threading.Condition()
        self._requests: dict[str, int] = {}
        self._details = {}
        self._exclusive: set[str] = set()
        self._blocked: set[str] = set()

    @contextmanager
    def lease(self, account: str, *, method="", path=""):
        token = object()
        with self._condition:
            if account in self._exclusive or account in self._blocked:
                raise PluginError('script_move_busy', '脚本正在迁移或等待恢复，请稍后再试。', 409)
            self._requests[account] = self._requests.get(account, 0) + 1
            self._details[token] = dict(account=account, method=method,
                                        path=path.split('?', 1)[0], started=time.monotonic())
        def release():
            with self._condition:
                if self._details.pop(token, None) is None:
                    return
                remaining = self._requests[account] - 1
                if remaining:
                    self._requests[account] = remaining
                else:
                    del self._requests[account]
                self._condition.notify_all()
        try:
            yield release
        finally:
            release()

    @contextmanager
    def exclusive(self, accounts, *, labels=None):
        accounts = {accounts} if isinstance(accounts, str) else set(accounts)
        with self._condition:
            busy = accounts & self._exclusive | {a for a in accounts if self._requests.get(a, 0)}
            if busy:
                now = time.monotonic()
                requests = [dict(account=d['account'], method=d['method'], path=d['path'],
                                 durationSeconds=round(now-d['started'], 3))
                            for d in self._details.values() if d['account'] in busy]
                logger.warning('script_move_busy accounts=%s requests=%s', sorted(busy), requests)
                names = '、'.join((labels or {}).get(a, '工作台') for a in sorted(busy))
                raise PluginError('script_move_busy', names + '插件正在处理请求，请稍后再移动脚本。', 409)
            self._exclusive.update(accounts)
        try:
            yield
        finally:
            with self._condition:
                self._exclusive.difference_update(accounts)
                self._condition.notify_all()

    def set_blocked(self, accounts, blocked: bool):
        accounts = {accounts} if isinstance(accounts, str) else set(accounts)
        with self._condition:
            if blocked:
                self._blocked.update(accounts)
            else:
                self._blocked.difference_update(accounts)
            self._condition.notify_all()

    def is_blocked(self, account: str) -> bool:
        with self._condition:
            return account in self._blocked


move_guard = MoveGuard()
lease = move_guard.lease
exclusive = move_guard.exclusive
set_blocked = move_guard.set_blocked
is_blocked = move_guard.is_blocked
