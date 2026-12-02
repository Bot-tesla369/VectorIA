"""Los comandos / configuran el TUI; no inician una petición de modelo."""
import threading
import unittest
from unittest.mock import MagicMock, patch
from helpers import ROOT  # noqa: F401
from vectoria.providers.terminal_controls import send_control


class TerminalControlsTest(unittest.TestCase):
    def session(self):
        return MagicMock(ready=True, lock=threading.Lock())

    @patch('vectoria.providers.terminal_controls._kitty_remote', return_value='Listo >')
    def test_menu_command_is_sent_without_waiting_for_a_reply(self, remote):
        bridge, session = MagicMock(), self.session()
        send_control(bridge, session, '/model')
        bridge.send.assert_called_once_with(session, '/model')
        bridge.ask.assert_not_called()
        bridge.wait_for_reply.assert_not_called()
        self.assertTrue(session.lock.acquire(blocking=False))

    @patch('vectoria.providers.terminal_controls._kitty_remote', return_value='Listo >')
    def test_clear_makes_the_context_be_sent_again(self, remote):
        session = self.session()
        session.context = {'agent': 'rol'}
        send_control(MagicMock(), session, '/model')
        self.assertTrue(session.context)
        send_control(MagicMock(), session, '/clear')
        self.assertEqual(session.context, {})

    @patch('vectoria.providers.terminal_controls._kitty_remote', return_value='Do you trust this folder?')
    def test_does_not_accept_trust_or_login(self, remote):
        bridge = MagicMock()
        with self.assertRaises(RuntimeError):
            send_control(bridge, self.session(), '/model')
        bridge.send.assert_not_called()

    def test_does_not_interrupt_an_agent_or_send_multiline_control(self):
        session = self.session()
        session.lock.acquire()
        with self.assertRaises(RuntimeError):
            send_control(MagicMock(), session, '/model')
        with self.assertRaises(ValueError):
            send_control(MagicMock(), self.session(), '/model\nyes')
