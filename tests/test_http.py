"""Offline Helix client tests with a synthetic HTTP transport."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from twitchAPI import (
    AuthType,
    Twitch,
    TwitchAPIException,
    TwitchBackendException,
    TwitchRateLimitException,
    UnauthorizedException,
)


def response(status=200, headers=None, body=None):
    value = requests.Response()
    value.status_code = status
    value.headers.update(headers or {})
    value._content = json.dumps(body if body is not None else {'data': []}).encode()
    return value


class HelixTests(TestCase):
    def setUp(self):
        self.transport = self.start_patch('requests.sessions.Session.request')
        self.client = Twitch('synthetic', authenticate_app=False)
        headers = patch.object(self.client, '_Twitch__generate_header', return_value={})
        headers.start()
        self.addCleanup(headers.stop)

    def start_patch(self, name, **kwargs):
        mock = patch(name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def clock(self):
        value = SimpleNamespace(now=100.25, sleeps=[])

        def advance(seconds):
            value.sleeps.append(seconds)
            value.now += seconds
            if len(value.sleeps) > 500:
                raise AssertionError('unbounded polling')

        self.start_patch('time.time', side_effect=lambda: value.now)
        self.start_patch('time.monotonic', side_effect=lambda: value.now)
        self.start_patch('time.sleep', side_effect=advance)
        return value

    def test_headerless_success_preserves_stream_dates_and_repeated_filters(self):
        self.transport.return_value = response(body={
            'data': [{'started_at': '2024-01-01T10:00:00Z', 'title': 'started_at'}],
            'pagination': {'cursor': 'next'},
        })
        result = self.client.get_streams(language=['fr', 'de'], after='a+/=&')
        self.assertEqual(result['data'][0]['started_at'], datetime(2024, 1, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(result['data'][0]['title'], 'started_at')
        self.assertEqual(result['pagination'], {'cursor': 'next'})
        _, kwargs = self.transport.call_args
        params = parse_qs(urlsplit(kwargs['url']).query)
        self.assertEqual(params['language'], ['fr', 'de'])
        self.assertEqual(params['after'], ['a+/=&'])
        self.assertEqual(kwargs['timeout'], (5, 30))

    def test_last_permitted_result_returns_before_one_deferred_wait(self):
        clock = self.clock()
        self.transport.side_effect = [
            response(headers={'ratelimit-remaining': '0', 'ratelimit-reset': '103'}),
            response(), response(),
        ]
        self.assertEqual(self.client.get_top_games(), {'data': []})
        self.assertEqual(clock.sleeps, [])
        self.client.get_top_games()
        self.client.get_top_games()
        self.assertEqual(clock.sleeps, [2.75])

    def test_missing_and_invalid_reset_never_discard_success(self):
        clock = self.clock()
        for reset in (None, '', 'not-a-date', '99'):
            headers = {'Ratelimit-Remaining': '0'}
            if reset is not None:
                headers['Ratelimit-Reset'] = reset
            self.transport.return_value = response(headers=headers)
            self.assertEqual(self.client.get_top_games(), {'data': []})
        self.assertEqual(clock.sleeps, [])

    def test_rejection_reports_retry_after_without_replaying(self):
        clock = self.clock()
        self.transport.side_effect = [response(429, {'Retry-After': '4'}), response()]
        with self.assertRaises(TwitchAPIException) as limited:
            self.client.get_top_games()
        self.assertEqual(limited.exception.retry_after, 4)
        self.assertEqual(self.transport.call_count, 1)
        self.assertEqual(clock.sleeps, [])
        self.client.get_top_games()
        self.assertEqual(clock.sleeps, [4])

    def test_rate_limit_without_headers_is_an_api_error(self):
        self.transport.return_value = response(429)
        with self.assertRaises(TwitchAPIException) as limited:
            self.client.get_top_games()
        self.assertIsNone(limited.exception.retry_after)
        self.transport.assert_called_once()

    def test_transient_read_failure_retries_once_and_stops(self):
        self.transport.side_effect = [response(503), response(), response(503), response(503)]
        self.assertEqual(self.client.get_top_games(), {'data': []})
        with self.assertRaises(TwitchBackendException):
            self.client.get_top_games()
        self.assertEqual(self.transport.call_count, 4)

    def test_server_error_does_not_repeat_a_write(self):
        self.transport.return_value = response(503)
        with self.assertRaises(TwitchBackendException):
            self.client.modify_channel_information('demo', title='New')
        self.transport.assert_called_once()

    def test_no_refresh_or_non_json_errors_do_not_mask_http_status(self):
        self.client.auto_refresh_auth = False
        for status, error in ((401, UnauthorizedException), (502, TwitchBackendException),
                              (503, TwitchBackendException), (504, TwitchBackendException)):
            value = response(status, {'Ratelimit-Remaining': '12'})
            value._content = b'non-json error'
            self.transport.return_value = value
            with self.subTest(status=status), self.assertRaises(error):
                self.client.get_top_games()

    def test_debug_logs_do_not_include_search_terms_or_cursors(self):
        self.transport.return_value = response(headers={'Ratelimit-Remaining': '10'})
        with self.assertLogs('twitchAPI.twitch', 'DEBUG') as logs:
            self.client.search_channels('private-query', after='private-cursor')
        self.assertNotIn('private-query', str(logs.output))
        self.assertNotIn('private-cursor', str(logs.output))

    def test_http_date_and_later_reset_define_one_cooldown(self):
        clock = self.clock()
        self.transport.side_effect = [
            response(429, {'Retry-After': 'Thu, 01 Jan 1970 00:01:45 GMT', 'Ratelimit-Reset': '103'}),
            response(),
        ]
        with self.assertRaises(TwitchRateLimitException) as limited:
            self.client.get_top_games()
        self.assertEqual(limited.exception.retry_after, 5)
        self.client.get_top_games()
        self.assertEqual(clock.sleeps, [4.75])

    def test_long_reset_returns_the_page_and_allows_later_resume(self):
        clock = self.clock()
        self.transport.side_effect = [
            response(headers={'Ratelimit-Remaining': '0', 'Ratelimit-Reset': '300'}), response()
        ]
        self.assertEqual(self.client.get_top_games(), {'data': []})
        with self.assertRaises(TwitchRateLimitException) as limited:
            self.client.get_top_games()
        self.assertEqual(limited.exception.retry_after, 200)
        self.transport.assert_called_once()
        self.assertEqual(clock.sleeps, [])
        clock.now = 300
        self.client.get_top_games()
        self.assertEqual(self.transport.call_count, 2)

    def test_delayed_backend_retries_only_with_a_short_delay(self):
        clock = self.clock()
        self.transport.side_effect = [
            response(503, {'Retry-After': '3'}), response(), response(503, {'Retry-After': '90'}),
        ]
        self.client.get_top_games()
        self.assertEqual(clock.sleeps, [3])
        with self.assertRaises(TwitchBackendException):
            self.client.get_top_games()
        self.assertEqual(clock.sleeps, [3])
        self.assertEqual(self.transport.call_count, 3)

    def test_all_write_methods_keep_body_and_configured_timeouts_without_503_replay(self):
        self.client.request_timeout = (2, 8)
        self.transport.return_value = response(503)
        for method in ('post', 'patch', 'put', 'delete'):
            with self.subTest(method=method):
                self.transport.reset_mock()
                send = getattr(self.client, f'_Twitch__api_{method}_request')
                with self.assertRaises(TwitchBackendException):
                    send('https://example.invalid/fixture', AuthType.NONE, [], {'test': True})
                self.transport.assert_called_once()
                _, kwargs = self.transport.call_args
                self.assertEqual(kwargs['method'].lower(), method)
                self.assertEqual(kwargs['timeout'], (2, 8))
                self.assertEqual(kwargs['json'], {'test': True})

    def test_timeout_does_not_trigger_a_second_request(self):
        self.transport.side_effect = requests.Timeout()
        with self.assertRaises(requests.Timeout):
            self.client.modify_channel_information('demo', title='New')
        self.transport.assert_called_once()

    def test_synthetic_refresh_is_limited_to_one_retry_per_request(self):
        self.transport.side_effect = [response(401), response(), response(401), response(401)]
        with patch.object(self.client, 'refresh_used_token') as refresh:
            self.assertEqual(self.client.get_top_games(), {'data': []})
            with self.assertRaises(UnauthorizedException):
                self.client.get_top_games()
            self.assertEqual(refresh.call_count, 2)
        self.assertEqual(self.transport.call_count, 4)
