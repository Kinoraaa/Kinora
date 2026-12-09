import sqlite3
from unittest import TestCase
from unittest.mock import Mock, call, patch

import server
from streams import events


class EventCreationTests(TestCase):
    def request(self, path='/api/live-rooms'):
        handler = Mock()
        handler.path = path
        handler._client_ip.return_value = '192.0.2.1'
        handler._ip_ban_reject.return_value = False
        handler._scrape_reject.return_value = False
        handler._read_body.return_value = b'{"title":"Evento de prueba"}'
        handler._session_user.return_value = {'id': 'google:moderator'}
        return handler

    def test_permission_database_failure_returns_json_without_closing_connection(self):
        handler = self.request()
        with patch.object(events, 'install_hooks'), patch.object(events, 'can_create', side_effect=sqlite3.OperationalError('database is locked')):
            server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(503, {'ok': False, 'error': 'db_busy'})

    def test_initialization_database_failure_returns_json(self):
        handler = self.request()
        with patch.object(events, 'install_hooks', side_effect=sqlite3.OperationalError('database is locked')):
            server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(503, {'ok': False, 'error': 'db_busy'})

    def test_unauthorized_account_still_cannot_create(self):
        handler = self.request()
        with patch.object(events, 'install_hooks'), patch.object(events, 'can_create', return_value=False):
            server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(403, {'ok': False, 'error': 'forbidden'})

    def test_missing_session_returns_401(self):
        handler = self.request()
        handler._session_user.return_value = None
        server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(401, {'ok': False, 'error': 'login_required'})

    def test_success_returns_created_event(self):
        handler = self.request()
        result = {'ok': True, 'event': {'id': 'test'}}
        with patch.object(events, 'install_hooks'), patch.object(events, 'create_event', return_value=result) as create:
            server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(200, result)
        self.assertEqual(create.call_args.args, ('google:moderator',))

    def test_legacy_creation_and_live_rooms_share_the_rate_limit(self):
        result = {'ok': True, 'event': {'id': 'test'}}
        with (
            patch.object(server._RL, 'allow', side_effect=[True, False]) as allow,
            patch.object(events, 'install_hooks'),
            patch.object(events, 'create_event', return_value=result) as create,
        ):
            legacy = self.request('/api/events')
            current = self.request()
            server.Handler.do_POST(legacy)
            server.Handler.do_POST(current)
        legacy.send_json.assert_called_once_with(200, result)
        current.send_rate_limited.assert_called_once_with(20)
        create.assert_called_once()
        self.assertEqual(allow.call_args_list, [call('192.0.2.1:/api/events:google:moderator', 60)] * 2)

    def test_live_room_view_preserves_the_event_id_and_session(self):
        handler = self.request('/api/live-rooms/view?id=room%2Dtest')
        payload = {'ok': True, 'event': {'id': 'room-test'}}
        with (
            patch.object(server._RL, 'allow', return_value=True),
            patch.object(events, 'install_hooks'),
            patch.object(events, 'get_event', return_value=payload) as get,
            patch.object(events, 'can_create', return_value=True),
        ):
            server.Handler.do_GET(handler)
        get.assert_called_once_with('room-test', 'google:moderator')
        handler.send_json.assert_called_once_with(200, payload)
        self.assertTrue(payload['event']['can_create'])

    def test_live_room_responses_are_no_store_even_without_a_session(self):
        handler = self.request()
        handler._session_user.return_value = None
        server.Handler.send_json(handler, 401, {'ok': False, 'error': 'login_required'})
        handler.send_header.assert_any_call('Cache-Control', 'no-store')
