"""JSON contracts shared by the source and research consumers."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from typing import Any


class ContractError(ValueError):
    """An input does not satisfy the public research contract."""


class ConflictError(ContractError):
    """An existing identity was presented with different content."""


def parse_timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ContractError('Expected a timezone-aware ISO timestamp')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ContractError('Invalid ISO timestamp: ' + value) from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ContractError('Timestamp requires a timezone')
    return result.astimezone(timezone.utc)


def json_copy(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ContractError('Expected finite JSON-serializable values') from exc
    return deepcopy(value)


def _base(value: dict, fields: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise ContractError('Expected a JSON object')
    missing = set(fields) - value.keys()
    if missing:
        raise ContractError('Missing fields: ' + ', '.join(sorted(missing)))
    result = json_copy(value)
    _string(result['id'], 'id')
    return result


def _string(value: Any, name: str, *, nullable: bool = False, empty: bool = False) -> None:
    if value is None and nullable:
        return
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ContractError(name + ' must be a string' + (' or null' if nullable else ''))


def _refs(value: Any) -> None:
    if not isinstance(value, list):
        raise ContractError('source_refs must be a list of IDs')
    for item in value:
        _string(item, 'source_ref')


def _time(value: Any, name: str, *, nullable: bool = True) -> None:
    if value is None and nullable:
        return
    try:
        parse_timestamp(value)
    except ContractError as exc:
        raise ContractError(name + ': ' + str(exc)) from exc


SOURCE_FIELDS = ('id', 'kind', 'source_uri', 'locator', 'author_id', 'author_name',
                 'event_at', 'published_at', 'acquired_at', 'generated_at', 'text', 'source_refs', 'coverage')
VIEWPOINT_FIELDS = ('id', 'source_refs', 'author_id', 'claim_type', 'subject', 'horizon',
                    'statement', 'conditions', 'unknowns', 'generated_at')
REFLECTION_FIELDS = ('id', 'source_refs', 'generated_at', 'evidence_available_at', 'text')
PACKET_FIELDS = ('id', 'cutoff', 'availability_mode', 'sources', 'viewpoints', 'hypotheses',
                 'reflections', 'market_snapshot', 'exclusions')
AVAILABILITY_MODES = ('system_acquired', 'public_reconstruction')
CLAIM_TYPES = ('condition', 'self_report', 'fact', 'hypothesis', 'forecast')


def validate_source_artifact(value: dict) -> dict:
    result = _base(value, SOURCE_FIELDS)
    for field in ('kind', 'source_uri'):
        _string(result[field], field)
    for field in ('author_id', 'author_name'):
        _string(result[field], field, nullable=True)
    _string(result['text'], 'text', empty=True)
    for field in ('locator', 'coverage'):
        if not isinstance(result[field], dict):
            raise ContractError(field + ' must be an object')
    for field in ('event_at', 'published_at', 'acquired_at', 'generated_at'):
        _time(result[field], field)
    _refs(result['source_refs'])
    if result['source_refs'] and result['generated_at'] is None:
        raise ContractError('Derived source needs its own generated_at')
    return result


def validate_viewpoint(value: dict) -> dict:
    result = _base(value, VIEWPOINT_FIELDS)
    _refs(result['source_refs'])
    if not result['source_refs']:
        raise ContractError('Viewpoint needs source evidence')
    _string(result['author_id'], 'author_id', nullable=True)
    if result['claim_type'] not in CLAIM_TYPES:
        raise ContractError('Unknown claim_type')
    _string(result['statement'], 'statement')
    if not isinstance(result['conditions'], list) or not isinstance(result['unknowns'], list):
        raise ContractError('conditions and unknowns must be lists')
    _time(result['generated_at'], 'generated_at', nullable=False)
    return result


def validate_reflection(value: dict) -> dict:
    result = _base(value, REFLECTION_FIELDS)
    _refs(result['source_refs'])
    if not result['source_refs']:
        raise ContractError('Reflection needs source evidence')
    _string(result['text'], 'text')
    _time(result['generated_at'], 'generated_at', nullable=False)
    _time(result['evidence_available_at'], 'evidence_available_at')
    return result


def validate_research_packet(value: dict) -> dict:
    result = _base(value, PACKET_FIELDS)
    _time(result['cutoff'], 'cutoff', nullable=False)
    if result['availability_mode'] not in AVAILABILITY_MODES:
        raise ContractError('Unknown availability_mode')
    for field in ('sources', 'viewpoints', 'hypotheses', 'reflections', 'exclusions'):
        if not isinstance(result[field], list):
            raise ContractError(field + ' must be a list')
    for field, validator in (('sources', validate_source_artifact), ('viewpoints', validate_viewpoint),
                             ('reflections', validate_reflection)):
        for item in result[field]:
            validator(item)
    boundary = parse_timestamp(result['cutoff'])
    identities = {}
    for field in ('sources', 'viewpoints', 'reflections'):
        for item in result[field]:
            if item['id'] in identities:
                raise ConflictError('Duplicate visible identity: ' + item['id'])
            identities[item['id']] = item
            clocks = ['generated_at']
            if field == 'sources':
                own = 'acquired_at' if result['availability_mode'] == 'system_acquired' else 'published_at'
                if item[own] is None:
                    raise ContractError('Visible source has unknown ' + own)
                clocks.append(own)
            elif field == 'reflections':
                if item['evidence_available_at'] is None:
                    raise ContractError('Visible reflection has unknown evidence_available_at')
                clocks.append('evidence_available_at')
            for clock in [*clocks, 'available_at']:
                if item.get(clock) is not None and parse_timestamp(item[clock]) > boundary:
                    raise ContractError('Future ' + clock + ' in visible object: ' + item['id'])
    visiting, complete = set(), set()
    def check_refs(identity):
        if identity not in identities:
            raise ContractError('Visible dependency is missing: ' + identity)
        if identity in visiting:
            raise ContractError('Cyclic visible dependency: ' + identity)
        if identity in complete:
            return
        visiting.add(identity)
        for reference in identities[identity]['source_refs']:
            check_refs(reference)
        visiting.remove(identity)
        complete.add(identity)
    for identity in identities:
        check_refs(identity)
    return result
