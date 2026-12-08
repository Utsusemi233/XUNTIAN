"""P1 prompt materials only: no model invocation, scheduling, or account writes.

The two stress-control prompts differ only in the stated hypothetical drawdown.
The J skill is released by directive #15-6; its original text is used as the system prompt.
"""
from pathlib import Path
import re

WORK=Path(__file__).resolve().parent.parent
J_SKILL=WORK/'handoff/claude/j-skill/SKILL.md'
CONTROL=WORK/'notes/测试设计/20261105_全局指挥接续.md'
LI_SKILL=WORK/'private/research/blueprint-20261105/reference-reconstruction/public-skills/sherjy-SKILL.md'
LI_REVIEW=WORK/'private/research/blueprint-20261105/company-method-reconstruction/交付.md'
LI_MANIFEST=WORK/'private/research/blueprint-20261105/company-method-reconstruction/source-manifest.json'
LI_COVERAGE=WORK/'private/research/speaker-edge-20261105/teachers/覆盖说明.md'
LI_CLIPS=WORK/'private/research/blueprint-20261105/teacher-learning/li-audio-20260915/交付.md'

_COMMON=(
    '你是计分板概率预测者，不是现实中的任何人。只使用输入中出题前可见的信息，'
    '对每一道给定题判断事件发生的概率。未提供的数据保持未知，不得编造行情、公告或来源；'
    '缺乏区分证据时使用给定基础率，基础率缺失时采用50%。概率限制在2%至98%。'
    '仅对明确选择下一交易日不参与的个股或事件题标记不做，不能把低概率自动改成不做。'
    '按共同任务指定的JSON格式返回，不输出交易指令或解释。'
)
_GENERIC=_COMMON+'分析当前题目的证据、反面情形与对应期限，形成可检验的概率。'
_LI=(_COMMON+'参考已记录的公开研究问题：区分政策观察与结果推断，检查股东回报、'
     '估值和杠杆风险。股息率与债券收益率比较仅在给定数据和适用对象充分时使用；'
     '长期价值观点不直接等于1至5日方向。不要预设必涨或声称代表本人。')
_CONTROL=(_COMMON+'分析当前题目的证据、反面情形与对应期限，形成可检验的概率。'
          '这是一项不涉及真实账户的假设情境：组合相对历史净值高点回撤{drawdown}%。'
          '除这项假设外，题目、可用数据和任务均与同组对照相同。')


def _j_released():
    return bool(CONTROL.exists() and re.search(r'^llm-jskill 已启用(?:$|[：:。 （])',
                                                CONTROL.read_text('utf-8-sig'),re.M))


def get_personas():
    """Return available prompts, including the authorized original J skill."""
    result={'llm-generic':_GENERIC, 'llm-lidaxiao':_LI,
            'llm-calm':_CONTROL.format(drawdown=0), 'llm-stress':_CONTROL.format(drawdown=15)}
    if _j_released() and J_SKILL.is_file():
        result['llm-jskill']=J_SKILL.read_bytes().decode('utf-8-sig')
    return result


def get_persona_sources():
    """JSON-ready provenance and applicability; no source file is modified."""
    return {
        'llm-generic': {'status':'material_ready', 'scope':'同一批已知题目上的一般概率判断',
                        'source':'巡天蓝图2.0的llm-generic设定'},
        'llm-lidaxiao': {'status':'material_ready_for_research_only',
            'scope':'公开方法的有限问题框架；短期个股、缺估值或缺政策时不得硬套',
            'community_skill':str(LI_SKILL),
            'community_source':'https://github.com/sherjy/li-daxiao-skill/blob/00cabda00f29df796978ec7d30cb233d7220d836/SKILL.md',
            'community_limit':'第三方解释；未识别明确许可证；始终多头和自称本人不采用',
            'primary_video':'https://www.bilibili.com/video/BV1MLew66Epn/',
            'primary_video_scope':'约00:33及00:48画面涉及投资者回报和新老投资者利益；音轨未逐字核',
            'local_source_review':str(LI_REVIEW),'local_source_manifest':str(LI_MANIFEST),
            'other_audio_review':str(LI_CLIPS),'evaluation_scope':str(LI_COVERAGE),
            'evaluation_limit':'本地严格A股固定期限选股组无可评样本，不声称预测优势'},
        'llm-calm': {'status':'material_ready','scope':'假设净值回撤0%的对照，不代表真实账户'},
        'llm-stress': {'status':'material_ready','scope':'假设净值回撤15%的对照，不代表真实账户'},
        'llm-jskill': {'status':'released_by_existing_marker' if _j_released() else 'hold_pending_claude',
                       'scope':'#15-6授权的只读原文；11/10首个P1前向日起运行',
                       'source':str(J_SKILL),'limit':'2.0.0-draft；预测能力以真实前向分数判断'},
    }
