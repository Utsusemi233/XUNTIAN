"""Checks for source clocks, units, missing drivers and full scenario recomputation."""
from copy import deepcopy
from pathlib import Path
import importlib.util
import json
import tempfile
import unittest

from xuntian.company import operating_scenario, quarter_cash_bridge, run_company_case
from xuntian.contracts import ContractError


T0 = '2026-01-01T00:00:00Z'
T1 = '2026-02-01T00:00:00.123456Z'
T2 = '2026-02-02T00:00:00Z'
PERIOD = dict(year=2025, kind='H1', start='2025-01-01', end='2025-06-30')


class QuarterCashTests(unittest.TestCase):
    def test_each_year_uses_its_own_half_year_and_preserves_cash_signs_and_units(self):
        def row(inflow, outflow, capex):
            return dict(operating_cash=inflow-outflow, operating_inflows=inflow, operating_outflows=-outflow,
                        sales_collected=inflow, purchases_paid=-outflow, long_asset_purchases=-capex)
        facts = dict(year=2026, unit='CNY_thousand', scope='consolidated', payment_sign='outflow_negative',
                     periods={'2025H1':row(40, 20, 5), '20259M':row(100, 50, 10),
                              '2026H1':row(75, 50, 6), '20269M':row(100, 85, 10)})
        bridge = quarter_cash_bridge(facts)
        self.assertEqual(bridge['quarters']['2025']['operating_cash'], '30000')
        self.assertEqual(bridge['quarters']['2026']['after_long_asset_purchases'], '-14000')
        self.assertEqual(bridge['yoy_change']['operating_cash'], '-40000')
        self.assertFalse(bridge['quarter_cfo_grew'])
        facts['periods']['2026H1']['operating_outflows'] = 50
        with self.assertRaisesRegex(ContractError, 'do not reconcile'):
            quarter_cash_bridge(facts)


def fixture():
    facts = {name: dict(value=value, unit=unit, period=PERIOD, symbol='TEST')
             for name, value, unit in [('revenue', 100, 'CNY_thousand'), ('cost', 60000, 'CNY')]}
    source = dict(id='s', kind='public_financial_facts', source_uri='https://example.test/report', locator={'page': 1},
                  author_id=None, author_name='Synthetic issuer', event_at=None, published_at=T0,
                  acquired_at=T0, generated_at=T1, text='Synthetic test facts', source_refs=[], coverage={}, facts=facts)
    assumption = dict(generated_at=T1, years_ahead=2, segments={
        'one': dict(annual_revenue_growth=0.1, annual_gross_margin_change_pp=-5)})
    case = dict(id='case', symbol='TEST', output_unit='CNY_thousand', base_period=PERIOD,
                segments=[dict(id='one', revenue=dict(source_ref='s', field='revenue'),
                               cost=dict(source_ref='s', field='cost'))], assumptions=assumption)
    return case, [source]


def calculate(case, sources, cutoff=T1):
    return operating_scenario(case, sources, cutoff=cutoff, generated_at=T2)


class CompanyTests(unittest.TestCase):
    def test_units_period_and_complete_projection(self):
        case, sources = fixture()
        out = calculate(case, sources)
        self.assertEqual(out['status'], 'computed')
        self.assertEqual(out['actual']['total']['cost'], 60)
        self.assertEqual(out['forecasts'][0]['period']['year'], 2026)
        self.assertEqual(out['forecasts'][0]['period']['kind'], 'H1')
        self.assertAlmostEqual(out['forecasts'][0]['total']['revenue'], 110)
        self.assertAlmostEqual(out['forecasts'][0]['total']['cost'], 71.5)
        self.assertAlmostEqual(out['forecasts'][1]['total']['gross_profit'], 36.3)

    def test_observed_and_generated_clocks_and_microsecond_boundary(self):
        case, sources = fixture()
        self.assertEqual(calculate(case, sources, '2026-02-01T00:00:00.123455Z')['status'], 'not_computable')
        case['assumptions']['generated_at'] = T0
        self.assertIn('after_cutoff', calculate(case, sources, '2026-02-01T00:00:00.123455Z')['reasons'][0])
        self.assertEqual(calculate(case, sources)['status'], 'computed')
        sources[0]['acquired_at'] = T2
        self.assertIn('after_cutoff', calculate(case, sources)['reasons'][0])
        sources[0]['acquired_at'] = None
        self.assertIn('unknown_acquired_at', calculate(case, sources)['reasons'][0])
        self.assertEqual(operating_scenario(case, sources, cutoff=T1, generated_at=T2,
                                          availability_mode='public_reconstruction')['status'], 'computed')

    def test_future_source_dependency_cannot_be_borrowed(self):
        case, sources = fixture()
        parent = deepcopy(sources[0]); parent.update(id='parent', acquired_at=T2)
        sources[0]['source_refs'] = ['parent']
        out = calculate(case, [*sources, parent])
        self.assertEqual(out['status'], 'not_computable')
        self.assertIn('after_cutoff', out['reasons'][0])

    def test_missing_rate_unit_period_or_fact_is_explained(self):
        case, sources = fixture()
        for field in ['annual_revenue_growth', 'annual_gross_margin_change_pp']:
            with self.subTest(field=field):
                missing = deepcopy(case); del missing['assumptions']['segments']['one'][field]
                self.assertIn(field, calculate(missing, sources)['reasons'][0])
        bad = deepcopy(sources); bad[0]['facts']['cost']['unit'] = 'shares'
        self.assertIn('unit', calculate(case, bad)['reasons'][0])
        bad = deepcopy(sources); bad[0]['facts']['cost']['period'] = {**PERIOD, 'year': 2024}
        self.assertIn('period mismatch', calculate(case, bad)['reasons'][0])
        bad = deepcopy(sources); del bad[0]['facts']['cost']
        self.assertIn('missing_source_fact', calculate(case, bad)['reasons'][0])
        bad = deepcopy(sources); bad[0]['facts'] = None
        self.assertIn('missing_source_fact', calculate(case, bad)['reasons'][0])

    def test_zero_is_not_missing_and_no_implicit_margin(self):
        case, sources = fixture()
        sources[0]['facts']['cost']['value'] = 0
        case['assumptions']['segments']['one'] = dict(annual_revenue_growth=0, annual_gross_margin_change_pp=0)
        self.assertEqual(calculate(case, sources)['forecasts'][0]['total']['gross_margin'], 1)
        sources[0]['facts']['revenue']['value'] = 0
        self.assertIn('base revenue', calculate(case, sources)['reasons'][0])

    def test_sensitivity_recalculates_cost_and_profit_without_mutation(self):
        case, sources = fixture(); original = deepcopy(case)
        variant = deepcopy(case['assumptions'])
        variant['segments']['one'] = dict(annual_revenue_growth=-0.1, annual_gross_margin_change_pp=10)
        out = run_company_case(case, sources, cutoff=T1, generated_at=T2,
                               sensitivities=[dict(id='alternate', assumptions=variant)])
        final = out['sensitivities'][0]['result']['forecasts'][-1]['total']
        self.assertAlmostEqual(final['revenue'], 81)
        self.assertAlmostEqual(final['gross_profit'], 48.6)
        self.assertAlmostEqual(final['cost'], 32.4)
        self.assertEqual(case, original)
        self.assertNotIn('confidence_interval', out)

    def test_real_demo_consumer_writes_structured_output(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/company_demo.py'
        spec = importlib.util.spec_from_file_location('company_demo', path)
        demo = importlib.util.module_from_spec(spec); spec.loader.exec_module(demo)
        case, sources = fixture()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'case.json').write_text(json.dumps({'case': case}), encoding='utf-8')
            (root/'sources.json').write_text(json.dumps(sources), encoding='utf-8')
            args = ['--case', str(root/'case.json'), '--sources', str(root/'sources.json'),
                    '--output', str(root/'out.json'), '--cutoff', T1]
            self.assertEqual(demo.main(args), 0)
            self.assertEqual(json.loads((root/'out.json').read_text())['base']['status'], 'computed')
            with self.assertRaises(FileExistsError):
                demo.main(args)


if __name__ == '__main__':
    unittest.main()
