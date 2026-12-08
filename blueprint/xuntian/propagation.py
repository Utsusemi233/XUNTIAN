"""Finite, source-bound accounting/conditional propagation, not a causal DSL.

Facts are selected from visible SourceArtifacts. The only numeric operators are
signed sum, identity and equality. Unquantified mechanisms remain unresolved.
Shared additive lineage is checked before any requested aggregate is returned.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import math

from .contracts import ContractError, json_copy, parse_timestamp, validate_research_packet
from .experience import build_research_packet


CLAIMS = {'arithmetic', 'hypothesis', 'issuer_attribution', 'observed_association'}
DIRECTIONS = {'positive', 'negative', 'mixed', 'unknown'}
CONTEXT = ('object', 'period', 'currency', 'basis')
SCOPE = (*CONTEXT, 'unit', 'metric')


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return Decimal(str(value))


def _json_number(value):
    if value == value.to_integral_value():
        return int(value)
    result = float(value)
    if not math.isfinite(result):
        raise ArithmeticError('numeric_overflow')
    return result


def _semantic(scope):
    return 'metric:' + _hash(scope)


def _scope_known(scope):
    period = scope.get('period')
    if (any(not isinstance(scope.get(k), str) or not scope[k] or scope[k].lower() == 'unknown'
            for k in ('object', 'basis', 'unit', 'metric'))
            or not isinstance(period, dict) or not period.get('start') or not period.get('end')):
        return False
    try:
        start,end = date.fromisoformat(period['start']),date.fromisoformat(period['end'])
    except (TypeError, ValueError):
        return False
    if start > end:
        return False
    if period.get('kind') in ('H1', 'FY'):
        year = period.get('year')
        if type(year) is not int or year != start.year or start != date(year, 1, 1):
            return False
        expected_end = date(year, 6, 30) if period['kind'] == 'H1' else date(year, 12, 31)
        if end != expected_end:
            return False
    if scope['unit'].startswith(('CNY', 'USD')):
        return scope['currency'] == scope['unit'].split('_')[0]
    return True


def _shape(spec):
    if not all(isinstance(spec.get(k), str) and spec[k] for k in ('id', 'version', 'generated_at')):
        raise ContractError('Propagation requires id, version and actual specification generated_at')
    nodes, edges = spec.get('nodes'), spec.get('edges')
    if not isinstance(nodes, list) or not nodes or not isinstance(edges, list):
        raise ContractError('Finite nodes and edges required')
    by_id, links = {}, {}
    for node in nodes:
        identity = node.get('id')
        if not isinstance(identity, str) or not identity or identity in by_id:
            raise ContractError('Unique nonempty propagation node IDs required')
        if node.get('kind') not in {'fact', 'calculation', 'unquantified'} or 'value' in node:
            raise ContractError('Node facts must use a source selector, never an inline value')
        if not isinstance(node.get('scope'), dict) or set(node['scope']) != set(SCOPE):
            raise ContractError('Each node needs object/period/currency/basis/unit/metric scope')
        if node['kind'] == 'fact' and not isinstance(node.get('selector'), dict):
            raise ContractError('Fact node needs a SourceArtifact.facts selector')
        if node['kind'] == 'calculation' and node.get('operation') not in {'sum', 'identity', 'equal'}:
            raise ContractError('Only signed sum, identity and equality are supported')
        if node['kind'] == 'unquantified' and not node.get('unknown_reason'):
            raise ContractError('Unquantified mechanism requires its concrete missing evidence')
        by_id[identity] = node
    dependencies = {identity: set() for identity in by_id}
    incoming = defaultdict(list)
    for edge in edges:
        identity = edge.get('id')
        if not isinstance(identity, str) or not identity or identity in links:
            raise ContractError('Unique nonempty propagation edge IDs required')
        if edge.get('from') not in by_id or edge.get('to') not in by_id:
            raise ContractError('Propagation edge references an unknown node')
        if edge.get('direction') not in DIRECTIONS or edge.get('claim_type') not in CLAIMS:
            raise ContractError('Edge direction and claim_type must remain explicit')
        if not all(k in edge for k in ('unit', 'conditions', 'lag', 'falsifiers', 'source_refs')):
            raise ContractError('Edge needs unit, conditions, lag, falsifiers and source_refs')
        incoming[edge['to']].append(edge)
        dependencies[edge['to']].add(edge['from'])
        links[identity] = edge
    for node in nodes:
        if node['kind'] == 'fact' and incoming[node['id']]:
            raise ContractError('Source fact nodes cannot have numeric incoming edges')
        for record in [node, *incoming[node['id']]]:
            for field in ('conditions', 'falsifiers'):
                clauses = record.get(field, [])
                if not isinstance(clauses, list):
                    raise ContractError('Conditions/falsifiers must be finite boolean clauses')
                for clause in clauses:
                    if clause.get('node') not in by_id or type(clause.get('expected')) is not bool:
                        raise ContractError('A condition must name a boolean evidence node and expected value')
                    dependencies[node['id']].add(clause['node'])
    ordered, visiting, complete = [], set(), set()

    def visit(identity):
        if identity in visiting:
            raise ContractError('Cyclic propagation, including conditional dependencies: ' + identity)
        if identity in complete:
            return
        visiting.add(identity)
        for dep in sorted(dependencies[identity]):
            visit(dep)
        visiting.remove(identity)
        complete.add(identity)
        ordered.append(identity)

    for identity in by_id:
        visit(identity)
    branches = spec.get('branches', [])
    ids = [b.get('id') for b in branches]
    if len(ids) != len(set(ids)) or any(not isinstance(x, str) or not x for x in ids):
        raise ContractError('Unique branch IDs required')
    for branch in branches:
        if branch.get('claim_type') not in CLAIMS or not branch.get('outputs') or not set(branch['outputs']) <= set(by_id):
            raise ContractError('Branch must declare claim type and existing output nodes')
        for clause in [*branch.get('conditions', []), *branch.get('falsifiers', [])]:
            if clause.get('node') not in by_id or type(clause.get('expected')) is not bool:
                raise ContractError('Branch conditions must name boolean evidence nodes')
        for observation in branch.get('next_observations', []):
            if not observation.get('question') or not set(observation.get('distinguishes', [])) <= set(ids):
                raise ContractError('Distinguishing observation must name actual branches and a question')
    return by_id, incoming, ordered


def build_propagation(packet, specification, *, generated_at):
    """Evaluate one finite graph against the packet's evidence boundary.

    generated_at dates this new interpretation, never its original inputs.
    Lag is a declared delay from upstream data readiness, tested at packet.cutoff;
    it does not assert that an economic causal effect has been observed.
    """
    packet = validate_research_packet(packet)
    spec = json_copy(specification)
    at, cutoff = parse_timestamp(generated_at), parse_timestamp(packet['cutoff'])
    if at < cutoff or parse_timestamp(spec.get('generated_at', '')) > at:
        raise ContractError('Propagation cannot precede its packet or specification')
    by_id, incoming, ordered = _shape(spec)
    # Do not trust a caller's precomputed available_at over the source lineage.
    resolved = build_research_packet(packet['cutoff'], packet['sources'], packet['viewpoints'],
                    packet['reflections'], availability_mode=packet['availability_mode'])
    visible = {s['id']: s for s in resolved['sources']}
    exclusions = {s['id']: s for s in [*packet['exclusions'], *resolved['exclusions']]}
    results, edge_results, terms = {}, {}, {}

    def refs_for(references):
        refs, todo = set(), list(references)
        while todo:
            ref = todo.pop()
            if ref in refs:
                continue
            refs.add(ref)
            if ref in visible:
                todo.extend(visible[ref]['source_refs'])
        return sorted(refs)

    def metadata(record):
        gaps = []
        refs = record.get('source_refs', [])
        if not isinstance(refs, list) or any(not isinstance(r, str) for r in refs):
            raise ContractError('source_refs must be source IDs')
        for ref in refs:
            if ref not in visible:
                gaps.append('annotation_source_not_visible:' + ref)
        when = record.get('generated_at', spec['generated_at'])
        if parse_timestamp(when) > at:
            gaps.append('annotation_not_yet_generated')
        return gaps

    def gates(record, context=None):
        reasons, evidence, clocks, withdrawn = [], set(), [], False
        for field in ('conditions', 'falsifiers'):
            for clause in record.get(field, []):
                r = results[clause['node']]
                evidence.update(r['source_refs'])
                if r['ready_at']:
                    clocks.append(parse_timestamp(r['ready_at']))
                if context and any(r['scope'].get(k) != context.get(k) for k in ('object', 'period')):
                    reasons.append('boolean_premise_scope_mismatch:' + clause['node'])
                    continue
                if r['status'] == 'withdrawn':
                    withdrawn = True
                    reasons.append('withdrawn_premise:' + clause['node'])
                elif r['status'] != 'computed' or type(r['value']) is not bool:
                    reasons.append('unknown_boolean_premise:' + clause['node'])
                elif (field == 'conditions' and r['value'] != clause['expected'] or
                      field == 'falsifiers' and r['value'] == clause['expected']):
                    withdrawn = True
                    reasons.append(('falsifier_triggered:' if field == 'falsifiers' else 'premise_denied:') + clause['node'])
        return withdrawn, reasons, evidence, clocks

    for identity in ordered:
        node = by_id[identity]
        scope = node['scope']
        withdrawn, reasons, evidence, clocks = gates(node, scope)
        reasons.extend(metadata(node))
        if not _scope_known(scope):
            reasons.append('unestablished_scope')
        evidence.update(node.get('source_refs', []))
        result = dict(id=identity, kind=node['kind'], label=node.get('label', identity), scope=scope,
                      version=node.get('version', spec['version']),
                      generated_at=generated_at, available_at=generated_at,
                      specification_generated_at=node.get('generated_at', spec['generated_at']),
                      incoming_directions=[{'edge_id': e['id'], 'direction': e['direction'], 'claim_type': e['claim_type']}
                                           for e in incoming[identity]],
                      conditions=node.get('conditions', []), falsifiers=node.get('falsifiers', []),
                      next_observations=node.get('next_observations', []),
                      lag={'own_seconds': 0, 'basis': 'selected fact or incoming edge readiness',
                           'incoming': [{'edge_id': e['id'], **(e['lag'] if isinstance(e['lag'], dict) else {'seconds': None})}
                                        for e in incoming[identity]]},
                      value=None, status='unknown', reasons=[], ready_at=None,
                      source_refs=[], selector=node.get('selector'), operation=node.get('operation'))
        lineage = {}
        value = None
        if node['kind'] == 'fact':
            selector = node['selector']
            ref, field = selector.get('source_ref'), selector.get('field')
            if not isinstance(ref, str) or not isinstance(field, str):
                raise ContractError('Fact selector needs source_ref and field')
            evidence.add(ref)
            source = visible.get(ref)
            fact = source.get('facts', {}).get(field) if source else None
            if not source:
                reasons.append('source_not_visible:' + ref)
                result['source_exclusion'] = exclusions.get(ref)
            elif not isinstance(fact, dict):
                reasons.append('missing_source_fact:' + ref + ':' + field)
            else:
                effective = max([parse_timestamp(source['available_at']),
                    *[parse_timestamp(fact[k]) for k in ('generated_at', 'available_at') if fact.get(k)]])
                clocks.append(effective)
                not_yet = effective > cutoff
                if not_yet:
                    reasons.append('fact_not_yet_available')
                actual_scope = {k: fact.get(k) for k in SCOPE}
                actual_scope['object'] = fact.get('object', fact.get('symbol'))
                result['source_fact_scope'] = actual_scope
                result['source_fact_status'] = None if not_yet else fact.get('status')
                if fact.get('object') is not None and fact.get('symbol') is not None and fact['object'] != fact['symbol']:
                    reasons.append('source_object_symbol_conflict')
                if actual_scope != scope:
                    reasons.append('source_fact_scope_mismatch')
                if not not_yet and fact.get('status') in ('withdrawn', 'retracted'):
                    withdrawn = True
                    reasons.append('source_fact_withdrawn')
                elif not not_yet and fact.get('status') in ('unknown', 'unavailable', 'not_observed', 'UNAVAILABLE'):
                    reasons.append('source_fact_status_unknown')
                if node.get('required_role') and fact.get('role') != node['required_role']:
                    reasons.append('source_fact_role_mismatch')
                if node.get('required_role') == 'prior_expectation':
                    if (fact.get('expectation_basis') != 'contemporaneous_expectation_record'
                            or not fact.get('recorded_at') or not fact.get('event_at')
                            or parse_timestamp(fact['recorded_at']) >= parse_timestamp(fact['event_at'])):
                        reasons.append('pre_event_expectation_not_established')
                value = None if not_yet else fact.get('value')
                if not_yet:
                    pass
                elif value is None:
                    reasons.append('source_fact_value_unknown')
                elif scope['unit'] == 'boolean':
                    if type(value) is not bool:
                        reasons.append('boolean_fact_required')
                elif _number(value) is None:
                    reasons.append('finite_numeric_fact_required')
                lineage = {_semantic(scope): 1, 'fact:' + ref + ':' + field: 1}
        else:
            contributions = []
            signed_terms = defaultdict(list)
            for edge in incoming[identity]:
                parent = results[edge['from']]
                gone, blocked, gate_refs, gate_clocks = gates(edge, scope)
                blocked.extend(metadata(edge))
                if parent['status'] != 'computed':
                    blocked.extend('upstream:' + parent['id'] + ':' + r for r in parent['reasons'])
                gone = gone or parent['status'] == 'withdrawn'
                lag = edge['lag'] if isinstance(edge['lag'], dict) else {}
                seconds = lag.get('seconds')
                if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
                    blocked.append('lag_not_established')
                ready = parse_timestamp(parent['ready_at']) if parent['ready_at'] else None
                if ready is not None and type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0:
                    ready += timedelta(seconds=seconds)
                    if ready > cutoff:
                        blocked.append('lag_not_elapsed_at_evidence_cutoff')
                if edge['unit'] != parent['scope']['unit']:
                    blocked.append('edge_unit_mismatch')
                if edge['claim_type'] == 'arithmetic':
                    keys = [k for k in CONTEXT if k != 'currency']
                    if node.get('operation') != 'equal':
                        keys.extend(('currency', 'unit'))
                    if any(parent['scope'].get(k) != scope.get(k) for k in keys):
                        blocked.append('edge_object_period_currency_basis_or_unit_mismatch')
                if edge['claim_type'] != 'arithmetic':
                    blocked.append('mechanism_not_quantified_as_arithmetic')
                if edge['claim_type'] == 'arithmetic' and not lag.get('basis'):
                    blocked.append('lag_basis_missing')
                edge_refs = refs_for([*parent['source_refs'], *gate_refs, *edge['source_refs']])
                data_clocks = [*gate_clocks, *([ready] if ready else [])]
                entry = {**json_copy(edge), 'status': 'withdrawn' if gone else 'unknown' if blocked else 'computed',
                         'version': edge.get('version', spec['version']),
                         'generated_at': generated_at, 'available_at': generated_at,
                         'specification_generated_at': edge.get('generated_at', spec['generated_at']),
                         'value': None, 'source_value': parent['value'], 'source_scope': parent['scope'], 'target_scope': scope,
                         'source_refs': edge_refs, 'reasons': list(dict.fromkeys(blocked)),
                         'ready_at': max(data_clocks).isoformat() if data_clocks else None}
                if gone:
                    withdrawn = True
                evidence.update(edge_refs)
                clocks.extend(data_clocks)
                reasons.extend('edge:' + edge['id'] + ':' + r for r in blocked)
                if not blocked and not gone:
                    entry['value'] = parent['value']
                    contributions.append((edge, parent))
                    sign = -1 if edge['direction'] == 'negative' else 1
                    if (node.get('operation') in ('sum', 'identity') and
                            edge['direction'] in ('positive', 'negative') and _number(parent['value']) is not None):
                        entry['value'] = _json_number(_number(parent['value']) * sign)
                    for key, coefficient in terms[parent['id']].items():
                        signed_terms[key].append(sign * coefficient)
                edge_results[edge['id']] = entry
            if node['kind'] == 'unquantified':
                reasons.append(node['unknown_reason'])
            elif not incoming[identity]:
                reasons.append('no_arithmetic_inputs')
            elif len(contributions) == len(incoming[identity]) and not reasons and not withdrawn:
                scopes = [p['scope'] for _, p in contributions]
                if any(any(s.get(k) != scopes[0].get(k) for k in (*CONTEXT, 'unit')) for s in scopes):
                    reasons.append('input_object_period_currency_basis_or_unit_mismatch')
                if (any(scope.get(k) != scopes[0].get(k) for k in CONTEXT if k != 'currency')
                        or node['operation'] != 'equal' and any(scope.get(k) != scopes[0].get(k) for k in ('unit', 'currency'))):
                    reasons.append('output_scope_mismatch')
                if any(s.get(k) is None for s in [scope, *scopes] for k in ('object', 'period', 'basis', 'unit', 'metric')):
                    reasons.append('unestablished_scope')
                op = node['operation']
                if op == 'equal':
                    if len(contributions) != 2 or scope['unit'] != 'boolean':
                        reasons.append('equality_needs_two_comparable_inputs_and_boolean_output')
                    elif not reasons:
                        value = contributions[0][1]['value'] == contributions[1][1]['value']
                else:
                    if op == 'identity' and len(contributions) != 1:
                        reasons.append('identity_needs_one_input')
                    if op == 'identity' and any(e['direction'] != 'positive' for e, _ in contributions):
                        reasons.append('identity_requires_positive_direction')
                    if any(e['direction'] not in ('positive', 'negative') for e, _ in contributions):
                        reasons.append('arithmetic_direction_unknown')
                    if any(_number(p['value']) is None for _, p in contributions):
                        reasons.append('finite_numeric_inputs_required')
                    overlap = [key for key, coefficients in signed_terms.items()
                               if abs(sum(coefficients)) > max(abs(c) for c in coefficients)]
                    if overlap:
                        reasons.append('overlapping_additive_lineage')
                        result['overlapping_terms'] = sorted(overlap)
                    if not reasons:
                        try:
                            value = _json_number(sum((_number(p['value']) * (-1 if e['direction'] == 'negative' else 1)
                                                     for e, p in contributions), Decimal(0)))
                        except ArithmeticError as exc:
                            reasons.append(str(exc))
                lineage = {key: sum(coefficients) for key, coefficients in signed_terms.items() if sum(coefficients)}
                lineage.setdefault(_semantic(scope), 1)
        result.update(status='withdrawn' if withdrawn else 'unknown' if reasons else 'computed',
                      value=None if withdrawn or reasons else value,
                      reasons=list(dict.fromkeys(reasons)), source_refs=refs_for(evidence),
                      ready_at=max(clocks).isoformat() if clocks else None,
                      additive_lineage=lineage)
        results[identity], terms[identity] = result, lineage

    branches = []
    for branch in spec.get('branches', []):
        withdrawn, reasons, evidence, clocks = gates(branch, results[branch['outputs'][0]]['scope'])
        reasons.extend(metadata(branch))
        evidence.update(branch.get('source_refs', []))
        for identity in branch['outputs']:
            r = results[identity]
            evidence.update(r['source_refs'])
            withdrawn = withdrawn or r['status'] == 'withdrawn'
            reasons.extend('output:' + identity + ':' + s for s in r['reasons'])
        branches.append({**json_copy(branch), 'status': 'withdrawn' if withdrawn else 'unresolved' if reasons else 'calculation_ready',
                         'version': branch.get('version', spec['version']),
                         'reasons': list(dict.fromkeys(reasons)), 'source_refs': refs_for(evidence),
                         'values': {identity: results[identity]['value'] for identity in branch['outputs']},
                         'aggregate_across_competing_branches': None})
    result = dict(id=spec['id'] + ':' + spec['version'], version=spec['version'], generated_at=generated_at,
                  available_at=generated_at, evidence_cutoff=packet['cutoff'], packet_id=packet['id'],
                  availability_mode=packet['availability_mode'], specification_sha256=_hash(spec),
                  topological_order=ordered, nodes=[results[i] for i in ordered],
                  edges=[edge_results[e['id']] for e in spec['edges']], branches=branches,
                  status='computed_with_unknowns' if any(r['status'] != 'computed' for r in results.values()) else 'computed',
                  trade_permission=False, causal_certification=False)
    result['sha256'] = _hash(result)
    return result
