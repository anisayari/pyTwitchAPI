#  Copyright (c) 2020. Lena "Teekeks" During <info@teawork.de>
"""Helper functions"""

import urllib.parse
import uuid
from typing import Union, List, Type, Optional
from json import JSONDecodeError
from aiohttp.web import Request
from dateutil import parser as du_parser
from enum import Enum
from .types import AuthScope
from urllib.parse import urlparse, parse_qs


TWITCH_API_BASE_URL = "https://api.twitch.tv/helix/"
TWITCH_AUTH_BASE_URL = "https://id.twitch.tv/"
TWITCH_PUB_SUB_URL = "wss://pubsub-edge.twitch.tv"


def extract_uuid_str_from_url(url: str) -> Union[str, None]:
    """Extracts a UUID string from a URL

    :param str url: The URL to parse
    :return: UUID string extracted from given URL or None if no UUID found
    :rtype: Union[str, None]
    """
    uuids = parse_qs(urlparse(url).query).get('uuid', [])
    return uuids[0] if len(uuids) > 0 else None


def build_url(url: str, params: dict, remove_none=False, split_lists=False, enum_value=True) -> str:
    """Build a valid url string

    :param url: base URL
    :param params: dictionary of URL parameter
    :param bool remove_none: if set all params that have a None value get removed |default| :code:`False`
    :param bool split_lists: if set all params that are a list will be split over multiple url
            parameter with the same name |default| :code:`False`
    :param bool enum_value: if true, automatically get value string from Enum values |default| :code:`True`
    :return: URL
    :rtype: str
    """
    parts = []
    for key, value in params.items():
        encoded_key = urllib.parse.quote(str(key), safe='')
        values = value if split_lists and isinstance(value, list) else [value]
        for item in values:
            if item is None:
                if not remove_none:
                    parts.append(encoded_key)
                continue
            if enum_value and isinstance(item, Enum):
                item = item.value
            parts.append(encoded_key + '=' + urllib.parse.quote(str(item), safe=''))
    if not parts:
        return url
    base, marker, fragment = url.partition('#')
    separator = '&' if '?' in base else '?'
    if '?' in base and base.endswith(('?', '&')):
        separator = ''
    return base + separator + '&'.join(parts) + marker + fragment


def get_uuid():
    """Returns a random UUID

    :rtype: :class:`~uuid.UUID`"""
    return uuid.uuid4()


async def get_json(request: 'Request') -> Union[list, dict, None]:
    """Tries to retrieve the json object from the body

    :param request: the request
    :return: the object in the body or None
    """
    if not request.can_read_body:
        return None
    try:
        data = await request.json()
        return data
    except JSONDecodeError:
        return None


def _convert_fields(value, fields, convert, selected=False):
    """Descend into results without treating every string in a list as a target."""
    if isinstance(value, list):
        return [_convert_fields(item, fields, convert, selected) for item in value]
    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = _convert_fields(item, fields, convert, key in fields)
    elif selected and isinstance(value, str) and not isinstance(value, Enum):
        return convert(value)
    return value


def make_fields_datetime(data: Union[dict, list], fields: List[str]):
    """Parse ISO timestamps under the named keys, treating empty dates as absent."""
    return _convert_fields(data, set(fields), lambda text: du_parser.isoparse(text) if text else None)


def build_scope(scopes: List[AuthScope]) -> str:
    """Builds a valid scope string from list

    :param list[~twitchAPI.types.AuthScope] scopes: list of :class:`~twitchAPI.types.AuthScope`
    :rtype: str
    :returns: the valid auth scope string
    """
    return ' '.join([s.value for s in scopes])


def fields_to_enum(data: Union[dict, list],
                   fields: List[str],
                   _enum: Type[Enum],
                   default: Optional[Enum]) -> Union[dict, list]:
    """Itterates a dict or list and tries to replace every dict entry with key in fields with the correct Enum value

    :param Union[dict, list] data: dict or list
    :param list[str] fields: list of keys to be replaced
    :param _enum: Type of Enum to be replaced
    :param default: The default value if _enum does not contain the field value
    :rtype: dict or list
    """
    def convert(text):
        try:
            return _enum(text)
        except ValueError:
            return default

    return _convert_fields(data, set(fields), convert)


def make_enum(data: str, _enum: Type[Enum], default: Enum) -> Enum:
    _enum_vals = [e.value for e in _enum.__members__.values()]
    if data in _enum_vals:
        return _enum(data)
    else:
        return default


def enum_value_or_none(enum):
    return enum.value if enum is not None else None


def datetime_to_str(dt):
    return dt.astimezone().isoformat() if dt is not None else None


def remove_none_values(d: dict) -> dict:
    """Removes items where the value is None from the dict.
    This returns a new dict and does not manipulate the one given."""
    return {k: v for k, v in d.items() if v is not None}
