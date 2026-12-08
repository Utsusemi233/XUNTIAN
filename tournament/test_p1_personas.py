import unittest
from unittest.mock import patch
import p1_personas
from p1_personas import get_personas,get_persona_sources

class PersonaTests(unittest.TestCase):
    def test_available_material_and_j_hold(self):
        with patch.object(p1_personas,'_j_released',return_value=False):
            prompts=get_personas();sources=get_persona_sources()
        self.assertEqual(set(prompts),{'llm-generic','llm-lidaxiao','llm-calm','llm-stress'})
        self.assertEqual(sources['llm-jskill']['status'],'hold_pending_claude')
        self.assertNotIn('llm-jskill',prompts)
        self.assertIn('第三方解释',sources['llm-lidaxiao']['community_limit'])
        self.assertTrue(all(isinstance(x,str) and x for x in prompts.values()))

    def test_control_pair_changes_only_hypothetical_drawdown(self):
        p=get_personas()
        self.assertEqual(p['llm-calm'].replace('回撤0%','回撤15%'),p['llm-stress'])
        self.assertIn('不涉及真实账户的假设',p['llm-calm'])

    def test_j_release_requires_existing_marker(self):
        with patch.object(p1_personas,'CONTROL') as control, patch.object(p1_personas,'J_SKILL') as skill:
            control.exists.return_value=True;skill.is_file.return_value=True
            skill.read_bytes.return_value='只读 J 草稿\r\n原样使用'.encode('utf8')
            control.read_text.return_value='等待 Claude\n'
            self.assertNotIn('llm-jskill',get_personas())
            control.read_text.return_value='llm-jskill 已启用：Claude 授权\n'
            self.assertEqual('只读 J 草稿\r\n原样使用',get_personas()['llm-jskill'])
            skill.is_file.return_value=False
            self.assertNotIn('llm-jskill',get_personas())

if __name__=='__main__':unittest.main()
