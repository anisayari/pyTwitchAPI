from datetime import datetime, timezone
from enum import Enum
from unittest import TestCase
from urllib.parse import parse_qsl, urlsplit

from twitchAPI.helper import build_url, fields_to_enum, make_fields_datetime


class Status(Enum):
    ACTIVE = 'active'
    UNKNOWN = 'unknown'


class HelperTests(TestCase):
    def test_datetime_converts_selected_keys_in_nested_results(self):
        data = {'data': [{'title': 'started_at', 'started_at': '2024-01-02T03:04:05Z',
                          'details': {'ended_at': ''}}, {'started_at': None}]}
        result = make_fields_datetime(data, ['started_at', 'ended_at'])
        self.assertEqual(result['data'][0]['title'], 'started_at')
        self.assertEqual(result['data'][0]['started_at'],
                         datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
        self.assertIsNone(result['data'][0]['details']['ended_at'])
        self.assertIsNone(result['data'][1]['started_at'])
        self.assertEqual(make_fields_datetime(result, ['started_at']), result)

    def test_enum_only_changes_selected_keys_and_their_list_items(self):
        data = [{'tags': ['active', 'test', None, 2], 'scopes': ['active', 'new', None]},
                {'nested': [{'status': 'active'}]}]
        converted = fields_to_enum(data, ['status', 'scopes'], Status, Status.UNKNOWN)
        self.assertEqual(converted[0]['tags'], ['active', 'test', None, 2])
        self.assertEqual(converted[0]['scopes'], [Status.ACTIVE, Status.UNKNOWN, None])
        self.assertEqual(converted[1]['nested'][0]['status'], Status.ACTIVE)

    def test_split_lists_encode_keys_and_preserve_existing_query_and_fragment(self):
        url = build_url('https://example.test/streams?first=2#top',
                        {'name & id': ['a+b', None, 'été'], 'status': Status.ACTIVE},
                        remove_none=True, split_lists=True)
        result = urlsplit(url)
        self.assertEqual(result.fragment, 'top')
        self.assertEqual(parse_qsl(result.query),
                         [('first', '2'), ('name & id', 'a+b'), ('name & id', 'été'), ('status', 'active')])

    def test_flags_and_no_parameters_keep_backward_compatible_shape(self):
        self.assertEqual(build_url('path', {'flag': None, 'name': 'a b'}), 'path?flag&name=a%20b')
        self.assertEqual(build_url('path', {'empty': []}, split_lists=True), 'path')
