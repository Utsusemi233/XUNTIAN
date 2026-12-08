"""Cutoff-aware retrieval of sources and explicitly recorded research annotations."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json

from .contracts import (AVAILABILITY_MODES, ConflictError, ContractError, parse_timestamp,
                        validate_source_artifact, validate_viewpoint, validate_reflection,
                        validate_research_packet)


def _collect(sources, viewpoints, reflections):
    objects = {}
    kinds = {}
    for kind, rows, validate in (('source', sources, validate_source_artifact),
                                 ('viewpoint', viewpoints, validate_viewpoint),
                                 ('reflection', reflections, validate_reflection)):
        for row in rows:
            item = validate(row)
            identity = item['id']
            if identity in objects and (objects[identity] != item or kinds[identity] != kind):
                raise ConflictError('Conflicting research identity: ' + identity)
            objects[identity] = item
            kinds[identity] = kind
    return objects, kinds


def build_research_packet(cutoff: str, sources=(), viewpoints=(), reflections=(), *,
                          availability_mode: str = 'system_acquired', packet_id: str | None = None) -> dict:
    """Build the source/experience portion of the common packet, without inferring annotations.

    source_refs are derivation dependencies. A native quotation is retained separately
    in a source's references, so a missing quoted original does not hide the new utterance.
    """
    boundary = parse_timestamp(cutoff)
    if availability_mode not in AVAILABILITY_MODES:
        raise ContractError('Unknown availability_mode')
    objects, kinds = _collect(sources, viewpoints, reflections)
    cache = {}
    visiting = set()

    def resolve(identity):
        if identity in cache:
            return cache[identity]
        if identity in visiting:
            raise ContractError('Cyclic source_refs: ' + identity)
        if identity not in objects:
            return None, ['missing_source_ref:' + identity]
        visiting.add(identity)
        item = objects[identity]
        kind = kinds[identity]
        times: list[datetime] = []
        reasons = []
        if kind == 'source':
            field = 'acquired_at' if availability_mode == 'system_acquired' else 'published_at'
            if item[field] is None:
                reasons.append('unknown_' + field)
            else:
                times.append(parse_timestamp(item[field]))
            if item['generated_at'] is not None:
                times.append(parse_timestamp(item['generated_at']))
        else:
            times.append(parse_timestamp(item['generated_at']))
            if kind == 'reflection':
                if item['evidence_available_at'] is None:
                    reasons.append('unknown_evidence_available_at')
                else:
                    times.append(parse_timestamp(item['evidence_available_at']))
        for reference in item['source_refs']:
            when, blocked = resolve(reference)
            if when is not None:
                times.append(when)
            reasons.extend('dependency:' + reference + ':' + reason for reason in blocked)
        visiting.remove(identity)
        result = (None if reasons or not times else max(times), list(dict.fromkeys(reasons)))
        cache[identity] = result
        return result

    selected = {'source': [], 'viewpoint': [], 'reflection': []}
    exclusions = []
    for identity in sorted(objects):
        when, reasons = resolve(identity)
        if when is not None and when > boundary:
            reasons = [*reasons, 'after_cutoff']
        if reasons or when is None:
            exclusions.append({'id': identity, 'object_type': kinds[identity], 'reasons': reasons,
                               'available_at': when.isoformat() if when else None})
        else:
            selected[kinds[identity]].append({**deepcopy(objects[identity]), 'available_at': when.isoformat(),
                                             'availability_basis': availability_mode})
    value = dict(id=packet_id or 'packet:' + hashlib.sha256(json.dumps(
        [cutoff, availability_mode, [selected[key] for key in ('source', 'viewpoint', 'reflection')]],
        sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()[:24],
        cutoff=cutoff, availability_mode=availability_mode, sources=selected['source'],
        viewpoints=selected['viewpoint'], hypotheses=[], reflections=selected['reflection'],
        market_snapshot=None, exclusions=exclusions)
    return validate_research_packet(value)


class ResearchStore:
    """Small deterministic source/annotation index; no shared database writes."""
    def __init__(self, sources=(), viewpoints=(), reflections=()):
        self._objects, self._kinds = _collect(sources, viewpoints, reflections)

    def _add(self, kind, row, validator):
        value = validator(row)
        identity = value['id']
        if identity in self._objects and (self._objects[identity] != value or self._kinds[identity] != kind):
            raise ConflictError('Conflicting research identity: ' + identity)
        self._objects[identity] = value
        self._kinds[identity] = kind

    def add_source(self, row: dict) -> None:
        self._add('source', row, validate_source_artifact)

    def add_viewpoint(self, row: dict) -> None:
        self._add('viewpoint', row, validate_viewpoint)

    def add_reflection(self, row: dict) -> None:
        self._add('reflection', row, validate_reflection)

    def get(self, identity: str) -> dict:
        return deepcopy(self._objects[identity])

    def packet(self, cutoff: str, *, availability_mode='system_acquired', packet_id=None) -> dict:
        groups = {kind: [row for identity, row in self._objects.items() if self._kinds[identity] == kind]
                  for kind in ('source', 'viewpoint', 'reflection')}
        return build_research_packet(cutoff, groups['source'], groups['viewpoint'], groups['reflection'],
                                     availability_mode=availability_mode, packet_id=packet_id)
