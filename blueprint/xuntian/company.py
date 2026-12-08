"""Issuer operating scenarios and period-matched consolidated cash-flow comparisons."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
import math

from .contracts import ContractError, parse_timestamp
from .experience import build_research_packet


_SCALES = {'CNY': Decimal(1), 'CNY_thousand': Decimal(1000),
           'CNY_million': Decimal(1000000)}


def quarter_cash_bridge(facts):
    """Subtract each year's first half from its nine months, retaining signed cash in CNY."""
    if facts["scope"] != "consolidated" or facts["payment_sign"] != "outflow_negative":
        raise ContractError("quarter cash comparison requires consolidated, signed cash flows")
    scale = _SCALES[facts["unit"]]
    quarters = {}
    fields = ("operating_cash", "operating_inflows", "operating_outflows",
              "sales_collected", "purchases_paid", "long_asset_purchases")
    for year in (facts["year"] - 1, facts["year"]):
        cumulative = []
        for term in ("H1", "9M"):
            row = facts["periods"][str(year) + term]
            values = {k: Decimal(str(row[k])) * scale for k in fields}
            if not all(v.is_finite() for v in values.values()):
                raise ContractError("cash flow must be finite")
            if values["operating_inflows"] + values["operating_outflows"] != values["operating_cash"]:
                raise ContractError("operating cash totals do not reconcile")
            cumulative.append(values)
        half, nine = cumulative
        quarter = {k: nine[k] - half[k] for k in fields}
        quarter["after_long_asset_purchases"] = quarter["operating_cash"] + quarter["long_asset_purchases"]
        quarter["other_operating_cash_net"] = quarter["operating_cash"] - quarter["sales_collected"] - quarter["purchases_paid"]
        quarters[str(year)] = quarter
    old, new = quarters.values()
    delta = {k: new[k] - old[k] for k in new}
    return {"unit": "CNY", "quarters": {y: {k: str(v) for k, v in row.items()} for y, row in quarters.items()},
            "yoy_change": {k: str(v) for k, v in delta.items()}, "quarter_cfo_grew": delta["operating_cash"] > 0}


class _InputError(ValueError):
    pass


def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _InputError(field + ': required finite number')
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise _InputError(field + ': invalid number') from exc
    if not number.is_finite():
        raise _InputError(field + ': required finite number')
    return number


def _period(value):
    if not isinstance(value, dict):
        raise _InputError('base_period: required object')
    year, kind = value.get('year'), value.get('kind')
    if isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= 9999:
        raise _InputError('base_period.year: required calendar year')
    if kind not in ('H1', 'FY'):
        raise _InputError('base_period.kind: supported periods are H1 and FY')
    expected = dict(year=year, kind=kind, start=date(year, 1, 1).isoformat(),
                    end=date(year, 6, 30).isoformat() if kind == 'H1' else date(year, 12, 31).isoformat())
    if value != expected:
        raise _InputError('base_period: dates must match the stated H1/FY period')
    return expected


def _float(value):
    result = float(value)
    if not math.isfinite(result):
        raise _InputError('calculation overflow')
    return result


def _row(identity, revenue, cost, unit_scale):
    gp = revenue - cost
    return dict(id=identity, revenue=_float(revenue / unit_scale), cost=_float(cost / unit_scale),
                gross_profit=_float(gp / unit_scale),
                gross_margin=None if revenue == 0 else _float(gp / revenue))


def operating_scenario(case, sources, *, cutoff, generated_at,
                       availability_mode='system_acquired'):
    """Calculate all years from visible sourced facts and explicit segment assumptions.

    case: id, symbol, base_period, output_unit, segments, assumptions. Each segment
    has id and revenue/cost selectors {source_ref, field}. Selectors resolve only
    into a visible SourceArtifact's facts dictionary. Each fact must supply
    value, unit, period and symbol. assumptions contains generated_at,
    years_ahead and segments[id] with annual_revenue_growth (fraction) and
    annual_gross_margin_change_pp (percentage points per year).

    Missing/hidden inputs return not_computable with reasons. No input is mutated.
    generated_at is this calculation's clock; cutoff is its evidence boundary.
    """
    result = dict(case_id=case.get('id') if isinstance(case, dict) else None,
                  status='not_computable', cutoff=cutoff, generated_at=generated_at,
                  availability_mode=availability_mode, reasons=[])
    try:
        boundary = parse_timestamp(cutoff)
        if parse_timestamp(generated_at) < boundary:
            raise _InputError('generated_at: calculation cannot precede its evidence cutoff')
        if not isinstance(case, dict) or not case.get('id') or not case.get('symbol'):
            raise _InputError('case: id and symbol are required')
        period = _period(case.get('base_period'))
        unit = case.get('output_unit')
        if unit not in _SCALES:
            raise _InputError('output_unit: supported units are CNY, CNY_thousand, CNY_million')
        scale = _SCALES[unit]
        assumptions = case.get('assumptions')
        if not isinstance(assumptions, dict) or not assumptions.get('generated_at'):
            raise _InputError('assumptions.generated_at: required actual assumption-generation clock')
        if parse_timestamp(assumptions['generated_at']) > boundary:
            raise _InputError('assumptions: after_cutoff')
        years = assumptions.get('years_ahead')
        if isinstance(years, bool) or not isinstance(years, int) or years < 1 or period['year'] + years > 9999:
            raise _InputError('assumptions.years_ahead: required positive whole number within calendar range')
        segments = case.get('segments')
        if not isinstance(segments, list) or not segments:
            raise _InputError('segments: at least one sourced segment is required')
        ids = [segment.get('id') for segment in segments if isinstance(segment, dict)]
        if len(ids) != len(segments) or any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
            raise _InputError('segments: each segment needs a unique nonempty id')
        drivers = assumptions.get('segments')
        if not isinstance(drivers, dict) or set(drivers) != set(ids):
            raise _InputError('assumptions.segments: must match all source segments exactly')
        packet = build_research_packet(cutoff, sources, availability_mode=availability_mode)
        visible = {source['id']: source for source in packet['sources']}
        exclusions = {item['id']: item['reasons'] for item in packet['exclusions']}
        evidence = []

        def metric(selector, label):
            if (not isinstance(selector, dict) or
                    not isinstance(selector.get('source_ref'), str) or not selector['source_ref'] or
                    not isinstance(selector.get('field'), str) or not selector['field']):
                raise _InputError(label + ': source_ref and field are required')
            ref, field = selector['source_ref'], selector['field']
            if ref not in visible:
                raise _InputError(label + ': source_not_visible:' + str(ref) + ':' + str(exclusions.get(ref, ['missing_source'])))
            facts = visible[ref].get('facts')
            fact = facts.get(field) if isinstance(facts, dict) else None
            if not isinstance(fact, dict):
                raise _InputError(label + ': missing_source_fact:' + str(field))
            if fact.get('symbol') != case['symbol'] or fact.get('period') != period:
                raise _InputError(label + ': source symbol/period mismatch')
            fact_unit = fact.get('unit')
            if fact_unit not in _SCALES:
                raise _InputError(label + ': unsupported or unknown source unit')
            amount = _number(fact.get('value'), label) * _SCALES[fact_unit]
            evidence.append(dict(source_ref=ref, field=field, unit=fact_unit,
                                 available_at=visible[ref]['available_at']))
            return amount

        calibrated = []
        for segment in segments:
            identity = segment['id']
            rev = metric(segment.get('revenue'), identity + '.revenue')
            cost = metric(segment.get('cost'), identity + '.cost')
            if rev <= 0 or cost < 0:
                raise _InputError(identity + ': base revenue must be positive to calibrate margin; cost must be nonnegative')
            driver = drivers[identity]
            if not isinstance(driver, dict):
                raise _InputError(identity + ': explicit driver object required')
            growth = _number(driver.get('annual_revenue_growth'), identity + '.annual_revenue_growth')
            delta = _number(driver.get('annual_gross_margin_change_pp'), identity + '.annual_gross_margin_change_pp') / 100
            if growth < -1:
                raise _InputError(identity + ': revenue growth below -100%')
            calibrated.append((identity, rev, cost, (rev - cost) / rev, growth, delta))

        actual_rows = [_row(identity, rev, cost, scale) for identity, rev, cost, *_ in calibrated]
        actual_total = _row('total', sum(x[1] for x in calibrated), sum(x[2] for x in calibrated), scale)
        forecasts = []
        for step in range(1, years + 1):
            projected, totals = [], [Decimal(0), Decimal(0)]
            for identity, base_rev, base_cost, base_margin, growth, delta in calibrated:
                revenue = base_rev * (1 + growth) ** step
                margin = base_margin + delta * step
                if margin > 1:
                    raise _InputError(identity + ': assumed margin exceeds 100% in year ' + str(period['year'] + step))
                cost = revenue * (1 - margin)
                projected.append({**_row(identity, revenue, cost, scale), 'assumed_gross_margin': _float(margin)})
                totals[0] += revenue
                totals[1] += cost
            year = period['year'] + step
            next_period = _period(dict(year=year, kind=period['kind'], start=date(year, 1, 1).isoformat(),
                                       end=date(year, 6, 30).isoformat() if period['kind'] == 'H1' else date(year, 12, 31).isoformat()))
            forecasts.append(dict(period=next_period, segments=projected, total=_row('total', *totals, scale)))
        result.update(status='computed', symbol=case['symbol'], unit=unit, base_period=period,
                      actual=dict(segments=actual_rows, total=actual_total), forecasts=forecasts,
                      assumptions=deepcopy(assumptions), evidence=evidence, packet_id=packet['id'],
                      formula={'revenue': 'base_revenue * (1 + annual_revenue_growth) ** years_ahead',
                               'gross_margin': 'base_gross_margin + annual_gross_margin_change_pp / 100 * years_ahead',
                               'cost': 'revenue * (1 - gross_margin)', 'gross_profit': 'revenue - cost'},
                      scope='gross_profit_only_same_period_in_later_years')
    except (ContractError, _InputError, ArithmeticError, ValueError) as exc:
        result['reasons'] = [str(exc)]
    return result


def run_company_case(case, sources, *, cutoff, generated_at, sensitivities=(),
                     availability_mode='system_acquired'):
    """Recompute the complete model for each separately timestamped assumption set.

    A sensitivity is {id, assumptions}, with the same full assumption schema as
    case. Results are deterministic scenarios, never probability intervals.
    """
    sources = list(sources)
    def calculate(value):
        return operating_scenario(value, sources, cutoff=cutoff, generated_at=generated_at,
                                  availability_mode=availability_mode)
    variants = []
    for variant in sensitivities:
        varied = deepcopy(case)
        varied['assumptions'] = deepcopy(variant.get('assumptions'))
        variants.append(dict(id=variant.get('id'), result=calculate(varied)))
    return dict(generated_at=generated_at, cutoff=cutoff, base=calculate(case), sensitivities=variants,
                interpretation='Explicit assumption scenarios, not confidence intervals or trade signals')
