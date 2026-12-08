"""Public source context for the existing single evening decision call."""
from datetime import datetime
from .kpl.context import build as kpl_context
from .kpl.market_features import context as kpl_market_context
from .kpl.content_context import context as kpl_content_context
from .sources.zt_ladder.adapter import context as ladder_context
from .sources.akshare_sources.collector import context as akshare_context


def build(day, as_of):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    return {
        'day': day,
        'information_cutoff': cutoff.isoformat(),
        'kpl': kpl_context(day, cutoff),
        'kpl_market': kpl_market_context(day, cutoff),
        'kpl_content': kpl_content_context(day, cutoff),
        'zt_ladder': ladder_context(day, cutoff),
        'akshare': akshare_context(day, cutoff),
        'usage': '供当前环境和主线候选判断；外部榜单不自动增加可交易标的，不改变模式资格或风控。',
    }
