"""The desktop must open and close without starting the browser subsystem."""
import asyncio
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

from musicfull.tasks import Worker


class WorkerStartupTests(unittest.TestCase):
    def worker(self):
        worker = Worker.__new__(Worker)
        worker.events, worker.commands = queue.Queue(), queue.Queue()
        worker.stop, worker.user_stop, worker.stop_queued = (threading.Event() for _ in range(3))
        return worker

    def test_idle_desktop_close_never_starts_browser_driver(self):
        worker = self.worker()
        worker.commands.put(('close', {}))
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', side_effect=AssertionError('Unrequested browser startup')) as driver, \
                patch('musicfull.tasks.connect') as connect:
            asyncio.run(worker.async_loop())
        driver.assert_not_called()
        connect.assert_not_called()

    def test_run_without_connection_reports_error_and_remains_responsive_without_driver(self):
        worker = self.worker()
        worker.commands.put(('run', {'quantity': 2, 'prompt': {}, 'pool': []}))
        worker.commands.put(('close', {}))
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', side_effect=AssertionError('Unrequested browser startup')) as driver, \
                self.assertLogs('musicfull.worker', level='ERROR'):
            asyncio.run(worker.async_loop())
        driver.assert_not_called()
        self.assertIn(('error', 'Clique em Conectar primeiro.'), list(worker.events.queue))
        self.assertEqual(sum(kind == 'idle' for kind, value in list(worker.events.queue)), 2)

    def test_failed_driver_start_can_be_retried_without_restarting_desktop(self):
        worker = self.worker()
        worker.commands.put(('connect', {'brave': 'local-browser'}))
        worker.commands.put(('connect', {'brave': 'local-browser'}))
        worker.commands.put(('close', {}))
        failed, recovered = AsyncMock(), AsyncMock()
        failed.__aenter__.side_effect = RuntimeError('local startup failure')
        recovered.__aenter__.return_value = object()
        context = SimpleNamespace(close=AsyncMock())
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', side_effect=[failed, recovered]) as factory, \
                patch('musicfull.tasks.connect', AsyncMock(return_value=(context, object()))) as connect, \
                patch('musicfull.tasks.Musicful', return_value=editor), self.assertLogs('musicfull.worker', level='ERROR'):
            asyncio.run(worker.async_loop())
        self.assertEqual(factory.call_count, 2)
        connect.assert_awaited_once()
        context.close.assert_awaited_once()
        recovered.__aexit__.assert_awaited_once()

    def test_shutdown_failure_and_timeout_are_logged_and_do_not_trap_worker(self):
        worker = self.worker()
        cancelled = []
        async def never_finishes():
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)
        context = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError('local close failure')))
        stack = SimpleNamespace(aclose=never_finishes)
        with patch('musicfull.tasks.SHUTDOWN_TIMEOUT', 0.01), self.assertLogs('musicfull.worker', level='WARNING') as logs:
            asyncio.run(worker.shutdown_services(context, stack))
        self.assertEqual(len(logs.records), 2)
        self.assertEqual(cancelled, [True])
        self.assertEqual([record.details['phase'] for record in logs.records], ['browser-context', 'driver'])

    def test_close_command_exits_after_context_error_and_releases_driver(self):
        worker = self.worker()
        worker.commands.put(('connect', {'brave': 'local-browser'}))
        worker.commands.put(('close', {}))
        manager = AsyncMock()
        context = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError('already closed')))
        editor = SimpleNamespace(check=AsyncMock(), apply_prompt=AsyncMock())
        with tempfile.TemporaryDirectory() as directory, patch('musicfull.tasks.DATA', Path(directory)), \
                patch('playwright.async_api.async_playwright', return_value=manager), \
                patch('musicfull.tasks.connect', AsyncMock(return_value=(context, object()))), \
                patch('musicfull.tasks.Musicful', return_value=editor), self.assertLogs('musicfull.worker', level='WARNING'):
            asyncio.run(worker.async_loop())
        manager.__aexit__.assert_awaited_once()
        self.assertTrue(worker.commands.empty())

    def test_service_that_suppresses_cancellation_is_reported_when_it_returns_late(self):
        worker = self.worker()
        async def delayed_cleanup():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(.02)
        context = SimpleNamespace(close=delayed_cleanup)
        stack = SimpleNamespace(aclose=AsyncMock())
        with patch('musicfull.tasks.SHUTDOWN_TIMEOUT', .01), self.assertLogs('musicfull.worker', level='WARNING') as logs:
            asyncio.run(worker.shutdown_services(context, stack))
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].details['phase'], 'browser-context')
        self.assertGreater(logs.records[0].details['elapsed_seconds'], .01)
        stack.aclose.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
