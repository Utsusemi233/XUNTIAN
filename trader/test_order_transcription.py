import unittest
from .order_transcription import apply_orders,order_source

class CopyOrders(unittest.TestCase):
    def setUp(self):
        self.contract=dict(id='S1:0',symbol='SZ000001',source='SZ000001限价10.00，09:35—10:30买5%；price>10.50放弃。',execution=dict(type='limit',start='09:35',end='10:30',limit_price=10.))
    def test_plain_limit_has_no_added_trigger_and_cancel_is_executable(self):
        clause=dict(at='09:35',until='10:30',symbol='SZ000001',conditions=[dict(field='price',op='gt',value=10.5)],mode='ever')
        response=dict(orders=[dict(id='S1:0',conditions=[dict(role='void_when',clause=clause,quote='price>10.50放弃')],manual_reference=[])])
        ex,_=apply_orders([self.contract],response)['S1:0']
        self.assertFalse(ex.get('when'));self.assertEqual(ex['void_when'],[clause]);self.assertEqual(ex['limit_price'],10.)
    def test_new_threshold_or_implicit_limit_trigger_is_rejected(self):
        clause=dict(at='09:35',until='10:30',symbol='SZ000001',conditions=[dict(field='price',op='lte',value=10.)])
        response=dict(orders=[dict(id='S1:0',conditions=[dict(role='when',clause=clause,quote='SZ000001限价10.00')])])
        with self.assertRaisesRegex(ValueError,'限价自动'):apply_orders([self.contract],response)
        response['orders'][0]['conditions'][0]['clause']['conditions'][0]['value']=9.8
        with self.assertRaisesRegex(ValueError,'数字无原话'):apply_orders([self.contract],response)
    def test_same_stock_alternative_keeps_only_exact_contract_line(self):
        source='SZ000001\n- A分歧低吸：限价10.00／09:35-10:30／10:30撤\n- B打板接力：限价11.00／13:00-14:30／封3分钟才挂'
        self.assertEqual(order_source(source,self.contract['execution']),source.splitlines()[1])
        common=source+'\n两张互斥、合计仓位5%，先成交另一张撤。'
        self.assertEqual(order_source(common,self.contract['execution']),common)
    def test_plain_buy_type_does_not_turn_a_priced_limit_into_manual_order(self):
        contract=dict(self.contract,source='买型：主升趋势低吸。SZ000001限价10.00，09:35–10:30买5%。')
        response=dict(orders=[dict(id='S1:0',conditions=[],manual_reference=['主升趋势低吸：趋势/低吸无量化阈值，仅人工参考。'])])
        ex,manual=apply_orders([contract],response)['S1:0']
        self.assertEqual(manual,[]);self.assertNotIn('unresolved_text',ex);self.assertFalse(ex.get('when'))
        contract['source']+='两张互斥，先成撤另一张。'
        response['orders'][0]['manual_reference']=['两张互斥（需人工处理）。']
        ex,manual=apply_orders([contract],response)['S1:0']
        self.assertEqual(manual,[contract['source']]);self.assertIn('unresolved_text',ex)

if __name__=='__main__':unittest.main()
