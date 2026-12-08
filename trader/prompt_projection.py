"""Lossless outbound compaction; the local decision input remains complete."""
from copy import deepcopy
import json


ENCODING = (
    'data是完整决定上下文。$table表示共享列名的记录表：columns依次对应每行rows的值，'
    '或column_values中的各列数组；count是行数，common是每行共有的字段。'
    '$slices表示将data还原后按lengths依次分回原数组；$literal是原对象的键值对。'
    '表中嵌套的表按同样方式读取。没有删行、舍入数值或改写文字。'
    '账户permissions.active_cards中的$active_card按card_id引用顶层active_cards的同一张完整卡片。'
    '所有qid、forecaster_id、prob及动作引用仍使用原值。'
)


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _pack(value):
    if isinstance(value, dict):
        if set(value) in ({'$table'},{'$slices'},{'$literal'}):
            return {'$literal': [[key,_pack(item)] for key,item in value.items()]}
        return {key: _pack(item) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    rows = [_pack(item) for item in value]
    if (len(value) < 3 or not isinstance(value[0], dict)
            or not all(isinstance(item, dict) and set(item) == set(value[0]) for item in value)
            or not all(isinstance(row,dict) and set(row)==set(value[0]) for row in rows)):
        if len(value)>=3 and all(isinstance(item,list) for item in value):
            sliced={'$slices': {'lengths':[len(item) for item in value],
                'data':_pack([item for group in value for item in group])}}
            if len(compact_json(sliced))<len(compact_json(rows)):return sliced
        return rows
    keys = list(value[0])
    # JSON equality keeps distinct values such as false, 0 and 0.0 distinct.
    common = {key: rows[0][key] for key in keys
              if all(compact_json(row[key]) == compact_json(rows[0][key]) for row in rows)}
    columns = [key for key in keys if key not in common]
    table = {'$table': {'columns': columns, 'common': common,
                       'rows': [[row[key] for key in columns] for row in rows]}}
    # Transposing lets nested daily/financial facts share their own columns,
    # instead of repeating those dictionaries inside every stock's table row.
    column_table={'$table': {'columns':columns,'common':common,'count':len(value),
        'column_values':[_pack([item[key] for item in value]) for key in columns]}}
    return min((rows,table,column_table),key=lambda item:len(compact_json(item)))


def project(payload):
    """Share only identical cards; retain differing permission-card versions."""
    data = deepcopy(payload)
    cards = {card['card_id']: card for card in data.get('active_cards', [])}
    permission_cards = data.get('account', {}).get('permissions', {}).get('active_cards', {})
    if isinstance(permission_cards, dict):
        for key, card in list(permission_cards.items()):
            if key in cards and compact_json(card) == compact_json(cards[key]):
                permission_cards[key] = {'$active_card': key}
    return {'encoding': ENCODING, 'data': _pack(data)}


def outbound_json(payload):
    return compact_json(project(payload))


def _unpack(value):
    if isinstance(value, list):
        return [_unpack(item) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {'$table'}:
        table = value['$table']
        if 'column_values' in table:
            columns=[_unpack(column) for column in table['column_values']]
            return [{**_unpack(table['common']),**{key:column[i] for key,column in zip(table['columns'],columns)}}
                for i in range(table['count'])]
        return [{**_unpack(table['common']),
                 **{key: _unpack(item) for key, item in zip(table['columns'], row)}}
                for row in table['rows']]
    if set(value)=={'$slices'}:
        sliced=value['$slices'];flat=_unpack(sliced['data']);result=[];start=0
        for length in sliced['lengths']:
            result.append(flat[start:start+length]);start+=length
        return result
    if set(value)=={'$literal'}:
        return {key:_unpack(item) for key,item in value['$literal']}
    return {key: _unpack(item) for key, item in value.items()}


def expand(projection):
    """Reconstruct all original fields for an offline comparison, without I/O."""
    data = _unpack(projection['data'])
    cards = {card['card_id']: card for card in data.get('active_cards', [])}
    permission_cards = data.get('account', {}).get('permissions', {}).get('active_cards', {})
    if isinstance(permission_cards, dict):
        for key, card in list(permission_cards.items()):
            if isinstance(card, dict) and set(card) == {'$active_card'}:
                permission_cards[key] = deepcopy(cards[card['$active_card']])
    return data
